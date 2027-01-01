# sim/run_sim_test_test.py
# Added 2026-11-06 -- queued item A (Ccode update.txt). Jay Pratt + AI (Claude Sonnet 5, Anthropic).
# Extended 2027-01-01 -- BUILD QUEUE ROUND 2, R3: checks for the
# chester.tick() wiring in run_scored() (see that function's own new
# line). Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Checks for score_faults()'s two new rules (sim/run_sim_test.py):
a catch only counts inside the fault's own window plus grace, and no
credit if the channel was already latched FAULT when the fault
started. Hand-built per_channel_log fixtures, not a full sim run --
same "small, fast, deterministic fixture" convention as
agents/gracie_test.py, not pytest.

Also checks (R3, BUILD QUEUE ROUND 2, 2027-01-01): Job 6 found
run_scored() built a ChesterAgent but never called chester.tick(), so
CHESTER's ghost-memory refresh and slow-pattern watch never ran in the
sim. These use short, hand-built timestamps/values through run_scored()
directly -- NOT build_clean_timeline() (that's pinned to a real,
~73-second-per-seed 21,600-sample run via sim.craft.TOTAL_SECONDS, far
too slow for a unit test) -- same "small, fast, deterministic fixture"
convention as the score_faults() checks above.

The window-bound fixture's numbers are not arbitrary: they mirror a
real regression found in the actual 50-seed batch (bg_jobs/queue/out/
job1_sim_50seeds.json, seed_201), verified directly against that file
and a fresh re-run before writing this test, not assumed from memory.
seed_201's noisy_sensor fault is on fuel_flow, window 12667..14467.
fuel_flow latches FAULT at sample 21078 -- 6611s after that window
closed, for a reason unrelated to noisy_sensor (left as background,
see score_background_false_alarms' own "fuel_flow first_sample_index:
21078"). The old, unbounded score_faults() scanned clear to the end of
the run and wrongly credited that same sample 21078 as noisy_sensor's
own "flagged" catch (delay=8411s) -- one real FAULT sample, double-
counted under two contradictory labels. None of seed_201's 4 faults
happens to start already-latched, so that rule's test below uses a
clean synthetic fixture instead of forcing a real case that doesn't
occur in this seed.

Run from the repo root:

    python -m sim.run_sim_test_test
"""

from datetime import datetime, timedelta

from agents.chester import ChesterAgent
from sim.rulebook import build_rule_book
from sim.run_sim_test import score_faults, FAULT_SCORE_GRACE_SECONDS, CHESTER_REFRESH_PERIOD_SECONDS, run_scored


def _entry(sample_index, severity, active=()):
    """One per_channel_log row. `active` names which of the sense-
    active keys are True this sample; everything else is False."""
    row = {
        "sample_index": sample_index, "severity": severity,
        "level_active": False, "jump_event": False,
        "leash_soft_active": False, "leash_hard_active": False,
        "stillness_active": False,
    }
    for key in active:
        row[key] = True
    return row


def _nominal_run(length, start=0):
    return [_entry(i, "NOMINAL") for i in range(start, start + length)]


def test_catch_outside_window_plus_grace_is_not_credited():
    """seed_201-shaped regression: a genuine catch inside the fault's
    own window, PLUS an unrelated later FAULT far past end_s+grace,
    must not be credited to this fault."""
    channel = "fuel_flow"
    fault = {"name": "noisy_sensor", "channel": channel, "start_s": 12667, "end_s": 14467}
    log = _nominal_run(12667, start=0)  # 0..12666, NOMINAL
    log += [_entry(i, "FAULT", active=("level_active",)) for i in range(12667, 12700)]  # genuine catch, inside window
    log += _nominal_run(21078 - 12700, start=12700)  # back to NOMINAL until the unrelated later fault
    log += [_entry(i, "FAULT", active=("level_active",)) for i in range(21078, 21085)]  # unrelated later FAULT
    per_channel_log = {channel: log}

    [result] = score_faults(per_channel_log, [fault])
    combined = result["senses"]["combined"]
    assert combined["flagged"] is True
    assert combined["flagged_delay_seconds"] == 0, "must attribute to the genuine in-window catch, not sample 21078"
    assert result["already_latched"] is False


def test_catch_only_after_window_plus_grace_is_missed_not_credited():
    """Same shape, but with NO genuine in-window catch at all -- only
    the far-away, unrelated FAULT. Must score as missed (None), not
    silently credit the unrelated one. This is exactly what the old,
    unbounded score_faults() got wrong on seed_201's noisy_sensor."""
    channel = "fuel_flow"
    fault = {"name": "noisy_sensor", "channel": channel, "start_s": 12667, "end_s": 14467}
    log = _nominal_run(21085)  # NOMINAL throughout, including the whole fault window + grace
    for i in range(21078, 21085):
        log[i] = _entry(i, "FAULT", active=("level_active",))  # unrelated later FAULT, same sample as real seed_201
    per_channel_log = {channel: log}

    default_result, = score_faults(per_channel_log, [fault])
    assert default_result["senses"]["combined"]["flagged"] is False, \
        "the unrelated FAULT at 21078 is 6611s past end_s=14467 -- well outside end_s + grace"

    # The OLD, unbounded behaviour (grace effectively covering the whole run) DID wrongly catch it --
    # proves the two code paths actually differ, not just that the new one happens to return None.
    old_style_result, = score_faults(per_channel_log, [fault], grace_seconds=10**6)
    assert old_style_result["senses"]["combined"]["flagged"] is True
    assert old_style_result["senses"]["combined"]["flagged_delay_seconds"] == 21078 - 12667


def test_grace_zero_excludes_a_catch_just_after_end_s():
    """grace=0 means exactly start_s..end_s, nothing past it -- the
    "also report every result at grace 0" requirement."""
    channel = "attitude_rate"
    fault = {"name": "stuck_sensor", "channel": channel, "start_s": 100, "end_s": 200}
    log = _nominal_run(205)
    log[204] = _entry(204, "FAULT", active=("stillness_active",))  # 4 samples past end_s
    per_channel_log = {channel: log}

    default_result, = score_faults(per_channel_log, [fault])  # default grace comfortably covers +4s
    assert default_result["senses"]["combined"]["flagged"] is True

    zero_grace_result, = score_faults(per_channel_log, [fault], grace_seconds=0)
    assert zero_grace_result["senses"]["combined"]["flagged"] is False, \
        "grace=0 must cut off exactly at end_s; sample 204 is past it"


def test_already_latched_before_fault_start_gets_no_credit():
    """Channel is already FAULT the sample before the fault starts,
    and stays FAULT all through the fault's own window -- that's a
    pre-existing false latch continuing, not this fault being caught.
    No seed in the real 50-seed batch happens to start this way (all 4
    of seed_201's faults begin from NOMINAL -- checked directly), so
    this is a clean synthetic fixture, not a real-data replay."""
    channel = "battery_current"
    fault = {"name": "bad_engine_burn", "channel": channel, "start_s": 50, "end_s": 70}
    log = _nominal_run(49)
    log += [_entry(i, "FAULT", active=("level_active",)) for i in range(49, 90)]  # latched from 49, through and past the fault
    per_channel_log = {channel: log}

    result, = score_faults(per_channel_log, [fault])
    assert result["already_latched"] is True
    for sense, scored in result["senses"].items():
        assert scored["noticed"] is False, (sense, scored)
        assert scored["flagged"] is False, (sense, scored)


def test_already_latched_check_ignores_a_fault_starting_at_sample_zero():
    """start_s=0 has no "sample before" to check -- treated as not
    already latched (nothing to inherit a false latch from)."""
    channel = "battery_voltage"
    fault = {"name": "dying_battery", "channel": channel, "start_s": 0, "end_s": 20}
    log = [_entry(i, "FAULT", active=("level_active",)) for i in range(25)]
    per_channel_log = {channel: log}

    result, = score_faults(per_channel_log, [fault])
    assert result["already_latched"] is False
    assert result["senses"]["combined"]["flagged"] is True
    assert result["senses"]["combined"]["flagged_delay_seconds"] == 0


def test_default_grace_is_stillness_window_not_an_invented_number():
    """The chosen grace must trace to a real, already-commissioned
    number (Stillness's own window), not a new one invented here."""
    from sim.blueprint import STILLNESS_WINDOW_SECONDS
    assert FAULT_SCORE_GRACE_SECONDS == STILLNESS_WINDOW_SECONDS


# --- R3, BUILD QUEUE ROUND 2 (2027-01-01): chester.tick() wiring -------

def _nominal_timeline(rule_book, n):
    """n seconds of every channel sitting at its own nominal midpoint
    -- no events, no faults, nothing for GRACIE to ever latch on."""
    start = datetime(2026, 1, 1)
    timestamps = [start + timedelta(seconds=i) for i in range(n)]
    values = {ch: [(r.level_low + r.level_high) / 2] * n for ch, r in rule_book.items()}
    return timestamps, values


def _battery_voltage_jump_fixture(n):
    """n seconds, every channel nominal except battery_voltage, which
    oscillates by 5x its own jump_limit every sample -- enough jump
    events (GRACIE never latches on jump alone, see run_sim_test.py's
    module docstring point 3 cross-reference in _SENSE_ACTIVE_KEY) to
    reach CHESTER's slow-pattern threshold while battery_voltage stays
    NOMINAL throughout, same shape as a real sustained-jump pattern."""
    rule_book, _ = build_rule_book()
    timestamps, values = _nominal_timeline(rule_book, n)
    rule = rule_book["battery_voltage"]
    mid = (rule.level_low + rule.level_high) / 2
    offset = 5 * rule.jump_limit
    for i in range(n):
        values["battery_voltage"][i] = mid + (offset if i % 2 == 0 else -offset)
    return rule_book, timestamps, values


def test_chester_tick_is_called_each_sample_in_run_scored():
    """Job 6's finding: run_scored() built a ChesterAgent but never
    called chester.tick(), so his ghost-memory layer never refreshed,
    however long the run. Run comfortably past one
    CHESTER_REFRESH_PERIOD_SECONDS and check the layer actually rolled
    over -- this only happens if tick() is being called every sample."""
    rule_book, _ = build_rule_book()
    n = int(CHESTER_REFRESH_PERIOD_SECONDS) + 50
    timestamps, values = _nominal_timeline(rule_book, n)

    _per_channel_log, _aggregate_log, craft = run_scored(
        rule_book, timestamps, values, events=[], faults=[], use_expected_causes=False,
    )
    assert len(craft["chester"].ghost_memory_layers()) > 1, \
        "ghost-memory layer never rolled over -- chester.tick() is not being called"


def test_chester_declares_and_holds_a_slow_pattern_from_sustained_jump_activity():
    """Sustained "noticed, never flagged" jump activity on one channel
    -- CHESTER's own Job 6 slow-pattern watch (module docstring point
    6) -- must actually fire once wired into the sim, with GRACIE's
    real KEEP_HOLDING answer (she's still NOMINAL by her own rule
    book, per agents/gracie.py's consider_slow_pattern())."""
    rule_book, timestamps, values = _battery_voltage_jump_fixture(n=20)

    per_channel_log, _aggregate_log, craft = run_scored(
        rule_book, timestamps, values, events=[], faults=[], use_expected_causes=False,
    )
    assert all(e["severity"] == "NOMINAL" for e in per_channel_log["battery_voltage"]), \
        "jump never latches on its own -- see run_sim_test.py's _SENSE_ACTIVE_KEY comment"

    history = craft["chester"].slow_pattern_history()
    assert len(history) == 1, history
    declared = history[0]
    assert declared["agent"] == "GRACIE"
    assert declared["channel"] == "battery_voltage"
    assert declared["outcome"] == "KEEP_HOLDING"

    held = craft["chester"].held_patterns()
    assert [(h["agent"], h["channel"]) for h in held] == [("GRACIE", "battery_voltage")]


def test_chester_ticking_never_changes_detection_or_ship_state():
    """CHESTER has no authority (agents/chester.py module docstring) --
    now that he actually ticks in the sim, his activity must make
    exactly zero difference to GRACIE/EDEN's own verdicts. Same
    sustained-jump scenario run twice: once with the real
    ChesterAgent.tick (this round's fix), once with it patched to the
    old no-op behaviour (chester built but never ticked, Job 6's
    finding) -- per_channel_log/aggregate_log (everything fault_
    detection/ghost-mode scoring reads) must come out byte-identical
    either way."""
    rule_book, timestamps, values = _battery_voltage_jump_fixture(n=20)

    with_tick_logs = run_scored(rule_book, timestamps, values, events=[], faults=[], use_expected_causes=False)
    with_tick_channel_log, with_tick_aggregate_log, with_tick_craft = with_tick_logs
    assert with_tick_craft["chester"].slow_pattern_history(), \
        "fixture must actually exercise CHESTER, or this comparison is vacuous"

    original_tick = ChesterAgent.tick
    ChesterAgent.tick = lambda self, now_seconds: None
    try:
        no_tick_channel_log, no_tick_aggregate_log, _no_tick_craft = run_scored(
            rule_book, timestamps, values, events=[], faults=[], use_expected_causes=False,
        )
    finally:
        ChesterAgent.tick = original_tick

    assert with_tick_channel_log == no_tick_channel_log
    assert with_tick_aggregate_log == no_tick_aggregate_log


def main():
    tests = [
        test_catch_outside_window_plus_grace_is_not_credited,
        test_catch_only_after_window_plus_grace_is_missed_not_credited,
        test_grace_zero_excludes_a_catch_just_after_end_s,
        test_already_latched_before_fault_start_gets_no_credit,
        test_already_latched_check_ignores_a_fault_starting_at_sample_zero,
        test_default_grace_is_stillness_window_not_an_invented_number,
        test_chester_tick_is_called_each_sample_in_run_scored,
        test_chester_declares_and_holds_a_slow_pattern_from_sustained_jump_activity,
        test_chester_ticking_never_changes_detection_or_ship_state,
    ]
    for test in tests:
        test()
    print("All sim scorer (score_faults) and chester-wiring (R3) checks passed.")


if __name__ == "__main__":
    main()
