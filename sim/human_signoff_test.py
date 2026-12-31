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


def _build(faults, heartbeat_window_seconds):
    bus = EventBus()
    gracie = GracieAgent(bus, {"temp_c": _rule()})
    eden = EdenAgent(bus, fault_class_table={"temp_c": {"level": FaultClass.BOOM}})
    orchestrator = EscalationOrchestrator(
        eden_rules={}, own_rules={},
        major_fault_window_seconds=5.0, non_urgent_fault_window_seconds=30.0,
        light_flag_cycle_minutes=15.0,
        signoff_heartbeat_window_seconds=heartbeat_window_seconds,
    )
    human = HumanSignoff(gracie, eden, orchestrator, faults, RESPONSE_DELAY_SECONDS)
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
    for second_offset in range(0, 13):
        human.tick(second_offset)
        assert human.safe_mode_triggered_this_tick == [], (second_offset, human.safe_mode_triggered_this_tick)

    assert eden.status != "SAFE_MODE", eden.status
    assert commands == [], commands
    # Fault window ends at 12 -- release fires once second_offset reaches
    # a tick at/past response_delay where the channel is no longer live.
    assert human.released_this_tick == [("temp_c", 56)], human.released_this_tick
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
    print("  ok: a heartbeat window shorter than the response delay genuinely triggers SAFE_MODE, logged and commanded")


def main():
    tests = [
        test_sane_heartbeat_window_never_affects_normal_release,
        test_unavailable_party_triggers_safe_mode,
    ]
    for test in tests:
        test()
    print("All HumanSignoff checks passed.")


if __name__ == "__main__":
    main()
