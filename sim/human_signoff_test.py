# sim/human_signoff_test.py
# Added 2026-12-30 -- Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Checks for HumanSignoff (sim/human_signoff.py) -- none existed
before this file. Focus of this round: C8 (BUILD QUEUE FROM THE
SAFETY CASE, 2026-12-30), SPEC.md's Sign-off rules, last row -- "any
party needed for a sign-off is unavailable -> safe mode" -- now wired
into this tracker's tick() for its HUMAN party (see sim/human_signoff.
py's own module docstring for why HUMAN is the only party checked
here).

Real GracieAgent + EdenAgent + EscalationOrchestrator + HumanSignoff,
wired the same way sim/run_sim_test.py's build_craft() does, trimmed
to one BOOM-classed channel -- not synthetic payloads, so a genuine
latch, a genuine release, and a genuine SAFE_MODE command on the bus
are all exercised for real.

HONEST CAVEAT, same as this round's write-up: no fault_injection.py
scenario makes a real party genuinely non-responding, so the real
50-seed run never reaches test_unavailable_party_triggers_safe_mode's
path -- it's reached here by deliberately configuring a heartbeat
window shorter than the response delay, not by a realistic fault
scenario. test_sane_heartbeat_window_never_affects_normal_release
proves the reverse: with a correctly-configured (longer) window, nothing
about this round's change alters the existing release behaviour.

Added 2027-01-01 (BUILD QUEUE ROUND 2, R2B -- "boom release needs the
reading settled too"): a settle_time_seconds constructor parameter and
the four tests R2B itself named (sign-off done + reading still out,
reading settled + sign-off not done, both -> release, dips back out
during settle -> restarts). test_sane_heartbeat_window_never_affects_
normal_release now has to make its reading genuinely recover (it
previously stayed at its fault-triggering value for the whole test,
which this round's new settled gate would now withhold release over
forever) -- recovering early enough that the settled clock is already
satisfied well before the existing response-delay/ground-truth gate
is, so the ORIGINAL point of that test (a sane heartbeat window never
affects release) still holds unchanged.

Run from the repo root:

    python -m sim.human_signoff_test
"""

from agents.eden import EdenAgent
from agents.escalation_orchestrator import EscalationOrchestrator, FaultClass, SignOffParty
from agents.gracie import GracieAgent
from agents.gracie_rulebook import ChannelRule
from core.bus import EventBus
from sim.human_signoff import HumanSignoff

RESPONSE_DELAY_SECONDS = 10.0
SETTLE_TIME_SECONDS = 5.0  # test-scale fixture, not a real craft number -- same as RESPONSE_DELAY_SECONDS above


def _rule():
    return ChannelRule(
        name="temp_c", units="C",
        level_high=55.0, level_low=-20.0,
        jump_limit=1000.0,
        leash_window_seconds=1.0, leash_slope_limit=1000.0,
        leash_soft_duration_seconds=1000.0, leash_hard_duration_seconds=2000.0,
        stuck_window_seconds=1.0, min_normal_noise=0.0,  # Stillness not exercised here
        level_fault_class=None, jump_fault_class=None, leash_soft_fault_class=None,
        leash_hard_fault_class=None, stillness_fault_class=None,  # Item C: not stated this round
        clock_fault_class=None, clock_repeated_fault_class=None,  # Item C: not stated this round
        clock_fault_repeat_count=3, clock_fault_repeat_window_seconds=60.0,  # fixture, not exercised here
    )


def _build(faults, heartbeat_window_seconds, settle_time_seconds=SETTLE_TIME_SECONDS):
    bus = EventBus()
    gracie = GracieAgent(bus, {"temp_c": _rule()})
    # R2B: level bounds must actually be set for confirm_settled() to
    # have anything to check against -- same (low=-20, high=55) bounds
    # _rule() itself uses, not a separate, looser copy.
    eden = EdenAgent(
        bus, fault_class_table={"temp_c": {"level": FaultClass.BOOM}},
        level_bounds_table={"temp_c": (-20.0, 55.0)},
    )
    orchestrator = EscalationOrchestrator(
        eden_rules={}, own_rules={},
        major_fault_window_seconds=5.0, non_urgent_fault_window_seconds=30.0,
        light_flag_cycle_minutes=15.0,
        signoff_heartbeat_window_seconds=heartbeat_window_seconds,
    )
    human = HumanSignoff(gracie, eden, orchestrator, faults, RESPONSE_DELAY_SECONDS, settle_time_seconds)
    commands = []
    bus.subscribe("cmd/propulsion", commands.append)
    return gracie, eden, orchestrator, human, commands


def test_sane_heartbeat_window_never_affects_normal_release():
    """Heartbeat window longer than the response delay (the sane,
    documented configuration -- see sim/run_sim_test.py's
    SIGNOFF_HEARTBEAT_WINDOW_SECONDS): the simulated human always
    eventually answers the same tick it's finally asked, so the new
    availability check must never fire, and the existing boom release
    behaviour must be completely unaffected."""
    heartbeat = {party: RESPONSE_DELAY_SECONDS * 2 for party in SignOffParty}
    faults = [{"channel": "temp_c", "start_s": 0, "end_s": 12}]
    gracie, eden, orchestrator, human, commands = _build(faults, heartbeat)

    gracie.process_readings({"temp_c": 56}, timestamp=0)  # latches BOOM (level fault)
    for second_offset in range(0, 5):
        human.tick(second_offset)
        assert human.safe_mode_triggered_this_tick == [], (second_offset, human.safe_mode_triggered_this_tick)
    # R2B: the reading itself genuinely recovers at t=5 -- settled long
    # enough (SETTLE_TIME_SECONDS=5) well before t=12, the response-
    # delay/ground-truth gate this test is actually about, so it's
    # that gate, not the settled one, being proven unaffected here.
    gracie.process_readings({"temp_c": 40}, timestamp=5)
    for second_offset in range(5, 13):
        human.tick(second_offset)
        assert human.safe_mode_triggered_this_tick == [], (second_offset, human.safe_mode_triggered_this_tick)

    assert eden.status != "SAFE_MODE", eden.status
    assert commands == [], commands
    # Fault window ends at 12 -- release fires once second_offset reaches
    # a tick at/past response_delay where the channel is no longer live
    # AND (R2B) the recovered reading has been settled long enough.
    assert human.released_this_tick == [("temp_c", 40)], human.released_this_tick
    print("  ok: a sane (longer-than-response-delay) heartbeat window never affects normal boom release")


def test_unavailable_party_triggers_safe_mode():
    """Heartbeat window deliberately SHORTER than the response delay:
    the human is declared unavailable before HumanSignoff would even
    finish asking it. Proves the link is real -- SAFE_MODE actually
    fires, eden.status flips, and a real SAFE_MODE command publishes
    on cmd/propulsion -- not just a theoretical code path."""
    heartbeat = {party: RESPONSE_DELAY_SECONDS for party in SignOffParty}
    heartbeat[SignOffParty.HUMAN] = 3.0  # shorter than RESPONSE_DELAY_SECONDS=10
    faults = [{"channel": "temp_c", "start_s": 0, "end_s": 999}]  # always live -- irrelevant here
    gracie, eden, orchestrator, human, commands = _build(faults, heartbeat)

    gracie.process_readings({"temp_c": 56}, timestamp=0)  # latches BOOM

    for second_offset in range(0, 3):
        human.tick(second_offset)
        assert human.safe_mode_triggered_this_tick == [], (second_offset, human.safe_mode_triggered_this_tick)
    assert eden.status != "SAFE_MODE", eden.status

    human.tick(3)  # elapsed == heartbeat window, still well short of response_delay_seconds=10
    assert human.safe_mode_triggered_this_tick == [("temp_c", 56)], human.safe_mode_triggered_this_tick
    assert eden.status == "SAFE_MODE", eden.status
    assert len(commands) == 1 and commands[0]["command"] == "SAFE_MODE", commands
    assert commands[0]["reason"] == "SIGNOFF_PARTY_UNAVAILABLE_BOOM", commands[0]

    # The channel's own sign-off tracking is cleared, not stuck waiting
    # forever on a party that's already been declared unavailable.
    assert "temp_c" not in human._fault_since
    assert "temp_c" not in human._signoff_states
    # R2B: the settled clock is cleared too -- a later re-latch must
    # start its own settled streak fresh, not inherit a stale one from
    # before this safe-mode trip.
    assert "temp_c" not in human._settled_since
    print("  ok: a heartbeat window shorter than the response delay genuinely triggers SAFE_MODE, logged and commanded")


def test_signoff_done_but_reading_still_out_withholds_release():
    """R2B, case 1: the ground-truth sign-off completes (the fault's
    own window closes early) but the reading itself never recovers --
    stays at the fault-triggering value the whole test. Must never
    release, however long the sign-off side has been ready, and must
    keep retrying rather than discarding the sign-off state."""
    heartbeat = {party: RESPONSE_DELAY_SECONDS * 2 for party in SignOffParty}
    faults = [{"channel": "temp_c", "start_s": 0, "end_s": 5}]  # ground truth ends early
    gracie, eden, orchestrator, human, commands = _build(faults, heartbeat)

    gracie.process_readings({"temp_c": 56}, timestamp=0)  # latches BOOM, never recovers
    for second_offset in range(0, 30):
        human.tick(second_offset)
        assert human.released_this_tick == [], (second_offset, human.released_this_tick)
    # Sign-off is genuinely ready (elapsed past response_delay, ground
    # truth long closed) -- it's the settled check alone withholding,
    # so the state must still be alive, retrying, not abandoned.
    assert "temp_c" in human._fault_since
    assert "temp_c" in human._signoff_states
    assert "temp_c" not in human._settled_since
    print("  ok: sign-off done but the reading itself still out of bounds withholds release")


def test_reading_settled_but_signoff_not_done_withholds_release():
    """R2B, case 2: the reverse -- the reading recovers and stays
    settled well past settle_time_seconds, but the ground truth never
    says the fault has ended, so the human sign-off itself never
    completes (BOOM retests indefinitely). Must never release, however
    long the reading has been settled."""
    heartbeat = {party: RESPONSE_DELAY_SECONDS * 2 for party in SignOffParty}
    faults = [{"channel": "temp_c", "start_s": 0, "end_s": 999}]  # ground truth never ends
    gracie, eden, orchestrator, human, commands = _build(faults, heartbeat)

    gracie.process_readings({"temp_c": 56}, timestamp=0)  # latches BOOM
    human.tick(0)
    gracie.process_readings({"temp_c": 40}, timestamp=1)  # recovers almost immediately
    for second_offset in range(1, 30):
        human.tick(second_offset)
        assert human.released_this_tick == [], (second_offset, human.released_this_tick)
    # The settled side genuinely is satisfied -- it's the sign-off
    # side alone withholding.
    assert human._settled_long_enough("temp_c", 29)
    print("  ok: reading settled but sign-off never completes withholds release")


def test_both_satisfied_releases():
    """R2B, case 3: both halves true -- release fires once the later
    of the two conditions is satisfied, here the sign-off side
    (response_delay=10s, settled by t=6)."""
    heartbeat = {party: RESPONSE_DELAY_SECONDS * 2 for party in SignOffParty}
    faults = [{"channel": "temp_c", "start_s": 0, "end_s": 5}]
    gracie, eden, orchestrator, human, commands = _build(faults, heartbeat)

    gracie.process_readings({"temp_c": 56}, timestamp=0)
    human.tick(0)
    gracie.process_readings({"temp_c": 40}, timestamp=1)  # settled by t=1+5=6
    for second_offset in range(1, 10):
        human.tick(second_offset)
        assert human.released_this_tick == [], (second_offset, human.released_this_tick)
    human.tick(10)  # response_delay elapsed -- both halves satisfied now
    assert human.released_this_tick == [("temp_c", 40)], human.released_this_tick
    print("  ok: both the sign-off and the settled check satisfied together releases")


def test_dipping_back_out_during_settle_restarts_the_clock():
    """R2B, case 4: the reading recovers, partially settles, dips back
    out of bounds, then recovers again -- the settled clock must
    restart from the SECOND recovery, not resume (or keep) credit for
    the first. settle_time_seconds=12 here (> response_delay=10) so
    the settled clock, not the sign-off clock, is what this test is
    actually timing."""
    heartbeat = {party: RESPONSE_DELAY_SECONDS * 2 for party in SignOffParty}
    faults = [{"channel": "temp_c", "start_s": 0, "end_s": 2}]  # sign-off side ready well before t=10
    gracie, eden, orchestrator, human, commands = _build(faults, heartbeat, settle_time_seconds=12.0)

    gracie.process_readings({"temp_c": 56}, timestamp=0)  # latches
    human.tick(0)
    gracie.process_readings({"temp_c": 40}, timestamp=1)  # first recovery -- would be long-enough at 1+12=13 if uninterrupted
    for second_offset in range(1, 6):
        human.tick(second_offset)
    gracie.process_readings({"temp_c": 56}, timestamp=6)  # dips back out -- resets the clock
    human.tick(6)
    gracie.process_readings({"temp_c": 40}, timestamp=7)  # second recovery -- long-enough at 7+12=19
    for second_offset in range(7, 19):
        human.tick(second_offset)
        # t=13 is when the FIRST (interrupted) recovery would have
        # satisfied 12s if the dip hadn't reset it -- still withheld
        # here proves the restart, not just "eventually releases".
        assert human.released_this_tick == [], (second_offset, human.released_this_tick)
    human.tick(19)
    assert human.released_this_tick == [("temp_c", 40)], human.released_this_tick
    print("  ok: dipping back out of bounds during the settle window restarts the clock, not resumes it")


def main():
    tests = [
        test_sane_heartbeat_window_never_affects_normal_release,
        test_unavailable_party_triggers_safe_mode,
        test_signoff_done_but_reading_still_out_withholds_release,
        test_reading_settled_but_signoff_not_done_withholds_release,
        test_both_satisfied_releases,
        test_dipping_back_out_during_settle_restarts_the_clock,
    ]
    for test in tests:
        test()
    print("All HumanSignoff checks passed.")


if __name__ == "__main__":
    main()
