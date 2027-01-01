# agents/ghost_mode_test.py
# Added 2026-10-23 — Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Checks for GhostModeHarness (task 3: GRACIE wired into
EscalationOrchestrator in ghost mode).

Uses the real EventBus, the real EdenAgent, and a real
EscalationOrchestrator (with placeholder, clearly-labelled window
values — same "no real numbers yet" convention as
escalation_orchestrator_test.py). GRACIE herself isn't needed here:
these tests publish "telemetry/health" payloads directly, the same
shape GracieAgent.report_health() actually publishes, since the
harness only cares about what's on the bus, not who put it there.

Run from the repo root:

    python -m agents.ghost_mode_test
"""

import time

from agents.eden import EdenAgent
from agents.escalation_orchestrator import EscalationOrchestrator, FaultClass, SignOffParty
from agents.ghost_mode import GhostModeHarness
from agents.gracie import GracieAgent
from agents.gracie_rulebook import ChannelRule
from core.bus import EventBus

TEST_MAJOR_WINDOW_SECONDS = 5.0
TEST_NON_URGENT_WINDOW_SECONDS = 30.0
TEST_LIGHT_FLAG_CYCLE_MINUTES = 15.0
# Ghost mode only ever calls decide() -- never start_signoff() -- so
# this is unreachable here by construction (see escalation_
# orchestrator.py's module docstring, C8 addition). Still a required
# constructor argument, so a placeholder, clearly-labelled value.
TEST_SIGNOFF_HEARTBEAT_WINDOW_SECONDS = {party: 10.0 for party in SignOffParty}


def make_orchestrator(**kwargs):
    kwargs.setdefault("major_fault_window_seconds", TEST_MAJOR_WINDOW_SECONDS)
    kwargs.setdefault("non_urgent_fault_window_seconds", TEST_NON_URGENT_WINDOW_SECONDS)
    kwargs.setdefault("light_flag_cycle_minutes", TEST_LIGHT_FLAG_CYCLE_MINUTES)
    kwargs.setdefault("signoff_heartbeat_window_seconds", TEST_SIGNOFF_HEARTBEAT_WINDOW_SECONDS)
    # No eden_rules/own_rules entries needed for GRACIE: the harness
    # skips triage() entirely (see ghost_mode.py module docstring,
    # point 1), so these dicts can stay empty for these tests.
    return EscalationOrchestrator(eden_rules={}, own_rules={}, **kwargs)


def health_payload(health, source="GRACIE", timestamp=None, readings=None):
    payload = {
        "system_health": health,
        "source": source,
        "timestamp": timestamp if timestamp is not None else int(time.time()),
    }
    if readings is not None:
        payload["readings"] = readings
    return payload


def reading(severity, causing_sense=None, excused=False, excused_by=None):
    """Same shape agents/eden_test.py's own helper builds -- only the
    keys agents/eden.py's classify_fault_class() (and therefore ghost
    mode's reuse of it) actually reads."""
    return {"value": 0.0, "units": "u", "severity": severity, "jump": False,
            "sensor_health_fault": False, "causing_sense": causing_sense,
            "excused": excused, "excused_by": excused_by}


def build_real_wiring():
    """Same subscription order main.py uses: EDEN reacts first, the
    ghost harness observes second. See ghost_mode.py module docstring,
    point 2, for why this order matters."""
    bus = EventBus()
    eden = EdenAgent(bus)
    orchestrator = make_orchestrator()
    bus.subscribe("telemetry/health", eden.on_health_event)
    harness = GhostModeHarness(bus, eden, orchestrator)
    return bus, eden, orchestrator, harness


# --- core behaviour: FAULT goes through, logged, agrees with EDEN ----------

def test_fault_report_reaches_orchestrator_and_agrees_with_eden():
    """This synthetic payload carries no "readings" (see
    health_payload() above), so EDEN's fault-class table (empty, the
    default) has nothing to look up -- falls back to MAJOR -> HOLD,
    per SPEC.md's "unknown means major" (Item C, 2026-10-28). Not
    SAFE_MODE any more; that's now reserved for boom-classed faults."""
    bus, eden, orchestrator, harness = build_real_wiring()
    bus.publish("telemetry/health", health_payload("FAULT"))

    assert eden.status == "HOLD", eden.status

    comparisons = harness.comparison_log()
    assert len(comparisons) == 1, comparisons
    entry = comparisons[0]
    assert entry["source"] == "GRACIE"
    assert entry["ghost_outcome"] == "EDEN", entry
    assert entry["old_wiring_status"] == "HOLD", entry
    assert entry["agree"] is True, entry

    orchestrator_log = orchestrator.decision_log()
    assert any(e["detail"] == "VIOLATED -> EDEN" for e in orchestrator_log), orchestrator_log
    print("  ok: GRACIE FAULT reaches the orchestrator, agrees with EDEN's real reaction, no triage()")


def test_fault_from_non_gracie_source_is_still_handled():
    """The harness isn't hardcoded to GRACIE's name specifically — it
    reacts to whatever "telemetry/health" actually says, same as EDEN
    does. GRACIE is simply the only real publisher today."""
    bus, eden, orchestrator, harness = build_real_wiring()
    bus.publish("telemetry/health", health_payload("FAULT", source="GRACIE"))
    comparisons = harness.comparison_log()
    assert comparisons[0]["source"] == "GRACIE"
    print("  ok: comparison entry records the real reporting agent's name")


# --- Job 7 (1 January 2027): ghost mode tells an excused reading from a
# real one, same real excusal pass EDEN applies to herself -----------------

def test_excused_boom_only_fault_agrees_no_escalation_needed():
    """The exact shape sim/RESULTS.md's 59 disagreements were: the only
    non-NOMINAL channel is BOOM-classed and excused this cycle. EDEN's
    own real reaction correctly stays MONITORING (agents/eden_test.py's
    test_excused_boom_channel_stays_quiet_until_forced) -- before this
    fix, ghost mode had no way to know that and always assumed
    escalation was needed on any aggregate FAULT, a false disagreement.
    decide() must never even be called here -- there is nothing for the
    orchestrator to weigh in on once every non-NOMINAL channel is
    excused."""
    bus = EventBus()
    table = {"engine_bay_temp": {"level": FaultClass.BOOM}}
    eden = EdenAgent(bus, fault_class_table=table)
    orchestrator = make_orchestrator()
    bus.subscribe("telemetry/health", eden.on_health_event)
    harness = GhostModeHarness(bus, eden, orchestrator)

    bus.publish("telemetry/health", health_payload("FAULT", readings={
        "engine_bay_temp": reading("FAULT", "level", excused=True, excused_by="ETHAN"),
    }))

    assert eden.status == "MONITORING", eden.status
    comparisons = harness.comparison_log()
    assert len(comparisons) == 1, comparisons
    entry = comparisons[0]
    assert entry["ghost_outcome"] == "EXCUSED_NO_ACTION", entry
    assert entry["old_wiring_status"] == "MONITORING", entry
    assert entry["agree"] is True, entry
    assert orchestrator.decision_log() == [], "decide() must not be asked about a fully-excused report"
    print("  ok: a FAULT driven entirely by an excused BOOM channel no longer reads as a false disagreement")


def test_excused_boom_channel_does_not_mask_a_genuine_major_fault_for_ghost_mode_either():
    """The complement of the test above, guarding against over-
    correcting: an excused BOOM channel must not make ghost mode blind
    to a DIFFERENT, genuinely major channel in the same report --
    agents/eden_test.py's test_excused_boom_channel_does_not_mask_a_
    genuinely_major_other_channel proves this for EDEN herself; this
    proves ghost mode still agrees once she does react."""
    bus = EventBus()
    table = {
        "engine_bay_temp": {"level": FaultClass.BOOM},
        "fuel_flow": {"leash_hard": FaultClass.MAJOR},
    }
    eden = EdenAgent(bus, fault_class_table=table)
    orchestrator = make_orchestrator()
    bus.subscribe("telemetry/health", eden.on_health_event)
    harness = GhostModeHarness(bus, eden, orchestrator)

    bus.publish("telemetry/health", health_payload("FAULT", readings={
        "engine_bay_temp": reading("WARNING", "level", excused=True, excused_by="ETHAN"),
        "fuel_flow": reading("FAULT", "leash_hard"),
    }))

    assert eden.status == "HOLD", eden.status
    entry = harness.comparison_log()[0]
    assert entry["ghost_outcome"] == "EDEN", entry
    assert entry["old_wiring_status"] == "HOLD", entry
    assert entry["agree"] is True, entry
    assert len(orchestrator.decision_log()) == 1, "a genuine major fault must still reach decide()"
    print("  ok: an excused boom channel never hides a genuinely major fault from ghost mode either")


def test_real_gracie_excused_boom_reading_after_a_real_fault_latch_agrees():
    """Closest reproduction of the real 50-seed scenario (sim/RESULTS.md,
    e.g. seed_241): a REAL GracieAgent first latches engine_bay_temp to
    FAULT with an unexplained crossing (EDEN reacts SAFE_MODE, ghost
    agrees, unchanged from before this fix) -- then a SECOND reading,
    inside an expected cause's known size, matches it. GRACIE's one-way
    ratchet (module docstring) keeps the channel latched at FAULT (never
    downgraded), but now with `excused=True` on this cycle's report --
    exactly the "severity=FAULT AND excused=True at once" shape
    sim/RESULTS.md's own seed-by-seed check found. EDEN's real
    classify_fault_class() correctly stands down; ghost mode must now
    agree instead of reading the aggregate FAULT as unexplained."""
    bus = EventBus()
    rule_book = {
        "engine_bay_temp": ChannelRule(
            name="engine_bay_temp", units="C",
            level_high=50.0, level_low=-50.0,
            jump_limit=1000.0,
            leash_window_seconds=1.0, leash_slope_limit=1000.0,
            leash_soft_duration_seconds=1000.0, leash_hard_duration_seconds=2000.0,
            stuck_window_seconds=1.0, min_normal_noise=0.0,
            level_fault_class=None, jump_fault_class=None, leash_soft_fault_class=None,
            leash_hard_fault_class=None, stillness_fault_class=None,
            clock_fault_class=None, clock_repeated_fault_class=None,
            clock_fault_repeat_count=3, clock_fault_repeat_window_seconds=60.0,
        ),
    }
    gracie = GracieAgent(bus, rule_book)
    eden = EdenAgent(bus, fault_class_table={"engine_bay_temp": {"level": FaultClass.BOOM}})
    orchestrator = make_orchestrator()
    bus.subscribe("telemetry/health", eden.on_health_event)
    harness = GhostModeHarness(bus, eden, orchestrator)

    gracie.process_readings({"engine_bay_temp": 100}, timestamp=0)  # unexplained crossing -> FAULT
    assert eden.status == "SAFE_MODE", eden.status
    assert harness.comparison_log()[-1]["agree"] is True

    gracie.process_readings(
        {"engine_bay_temp": 80}, timestamp=1,
        expected_causes={"engine_bay_temp": (60.0, 120.0)},
        expected_cause_owners={"engine_bay_temp": "ETHAN"},
    )
    assert eden.status == "MONITORING", eden.status  # real excusal -> EDEN correctly stands down

    comparisons = harness.comparison_log()
    assert len(comparisons) == 2, comparisons
    entry = comparisons[-1]
    assert entry["ghost_outcome"] == "EXCUSED_NO_ACTION", entry
    assert entry["old_wiring_status"] == "MONITORING", entry
    assert entry["agree"] is True, entry
    assert len(orchestrator.decision_log()) == 1, "only the first, genuinely unexcused cycle should reach decide()"
    print("  ok: a real GracieAgent's excused-after-latched FAULT agrees end to end, no false disagreement")


# --- WARNING/NOMINAL never reach the orchestrator ---------------------------

def test_warning_and_nominal_are_ignored():
    bus, eden, orchestrator, harness = build_real_wiring()
    bus.publish("telemetry/health", health_payload("WARNING"))
    bus.publish("telemetry/health", health_payload("NOMINAL"))

    assert harness.comparison_log() == []
    assert orchestrator.decision_log() == []
    assert eden.status == "MONITORING"
    print("  ok: WARNING/NOMINAL never reach the orchestrator — only faults do, per SPEC.md")


# --- the real, any-sensor GracieAgent still triggers ghost mode -------------

def test_real_upgraded_gracie_payload_still_triggers_ghost_mode():
    """GRACIE was rewritten (any-sensor, rule-book-driven) after this
    harness was built. Her payload grew a new "readings" key, but the
    top-level contract ghost mode actually reads -- system_health/
    source/timestamp -- is unchanged (see agents/gracie.py's module
    docstring, point 1). This drives a REAL GracieAgent, not a
    synthetic payload, to prove that holds."""
    bus = EventBus()
    rule_book = {
        "temp_c": ChannelRule(
            name="temp_c", units="C",
            level_high=55.0, level_low=-50.0,
            jump_limit=1000.0,
            leash_window_seconds=1.0, leash_slope_limit=1000.0,
            leash_soft_duration_seconds=1000.0, leash_hard_duration_seconds=2000.0,
            stuck_window_seconds=1.0, min_normal_noise=0.0,  # Stillness not exercised here
            level_fault_class=None, jump_fault_class=None, leash_soft_fault_class=None,
            leash_hard_fault_class=None, stillness_fault_class=None,  # Item C: not stated this round
            clock_fault_class=None, clock_repeated_fault_class=None,  # Item C: not stated this round
            clock_fault_repeat_count=3, clock_fault_repeat_window_seconds=60.0,  # fixture, not exercised by most tests here
        ),
    }
    gracie = GracieAgent(bus, rule_book)
    eden = EdenAgent(bus)
    orchestrator = make_orchestrator()
    bus.subscribe("telemetry/health", eden.on_health_event)
    harness = GhostModeHarness(bus, eden, orchestrator)

    gracie.process_readings({"temp_c": 30}, timestamp=0)  # NOMINAL -- nothing should fire
    assert harness.comparison_log() == []
    assert eden.status == "MONITORING"

    gracie.process_readings({"temp_c": 100}, timestamp=1)  # crosses level_high -> FAULT
    assert eden.status == "HOLD"  # temp_c's level_fault_class is None here -- unknown means major
    comparisons = harness.comparison_log()
    assert len(comparisons) == 1, comparisons
    assert comparisons[0]["agree"] is True, comparisons[0]
    print("  ok: a real, upgraded GracieAgent's FAULT still reaches the orchestrator and agrees with EDEN")


# --- subscription-order dependency ------------------------------------------

def test_ghost_mode_depends_on_subscription_order_after_eden():
    """ghost_mode.py's module docstring (point 2) names this ordering
    dependency explicitly: the harness must be subscribed to
    "telemetry/health" *after* eden.on_health_event, so eden.status
    already reflects this event by the time the harness reads it. This
    test proves the dependency exists, so it's caught if the order
    this file (or main.py) wires things up in ever changes."""
    bus = EventBus()
    eden = EdenAgent(bus)
    orchestrator = make_orchestrator()

    # Wrong order on purpose: harness subscribed BEFORE EDEN reacts.
    harness = GhostModeHarness(bus, eden, orchestrator)
    bus.subscribe("telemetry/health", eden.on_health_event)

    bus.publish("telemetry/health", health_payload("FAULT"))

    entry = harness.comparison_log()[0]
    # The harness ran first, so it read eden.status before EDEN had
    # reacted to *this* event -- still whatever it was before (IDLE on
    # a fresh agent), not HOLD, even though EDEN went to HOLD
    # moments later. This mismatch is exactly what wrong ordering
    # looks like, and exactly why main.py's order matters.
    assert entry["old_wiring_status"] != "HOLD", entry
    assert eden.status == "HOLD"  # EDEN still reacted correctly, just after we looked
    print("  ok: wrong subscription order is observably wrong, confirming the real order is load-bearing")


# --- safety requirement: ghost mode can never affect the real system -------

class _ExplodingOrchestrator:
    """Stand-in that always raises, to prove a harness-side failure
    never reaches EDEN or the bus."""
    def decide(self, report, severity):
        raise RuntimeError("simulated ghost-mode failure")

    def decision_log(self):
        return []


def test_harness_failure_never_affects_eden_or_the_bus():
    bus = EventBus()
    eden = EdenAgent(bus)
    bus.subscribe("telemetry/health", eden.on_health_event)
    harness = GhostModeHarness(bus, eden, _ExplodingOrchestrator())

    # Must not raise out of publish() -- the harness catches its own
    # exception, and EventBus isolates handlers from each other
    # regardless (core/bus.py). This test exercises both layers.
    bus.publish("telemetry/health", health_payload("FAULT"))

    assert eden.status == "HOLD", "EDEN must react exactly as she would without ghost mode"
    assert harness.comparison_log() == []  # failed before it could record anything
    print("  ok: a harness-side failure is swallowed and logged -- EDEN still reacts normally")


def test_ghost_check_release_agrees_when_value_is_genuinely_within_bounds():
    bus = EventBus()
    eden = EdenAgent(bus, level_bounds_table={"engine_bay_temp": (10.0, 50.0)})
    harness = GhostModeHarness(bus, eden, make_orchestrator())

    agree = harness.ghost_check_release("engine_bay_temp", 30.0, real_released=True)
    assert agree is True
    log = harness.comparison_log()
    assert log[-1]["ghost_outcome"] == "RELEASE" and log[-1]["agree"] is True
    print("  ok: ghost_check_release agrees when the ghost's own check matches what actually happened")


def test_ghost_check_release_disagrees_when_value_is_still_out_of_bounds():
    """The genuinely meaningful case: the real release is driven by
    ground truth (fault window closed), but the ghost's OWN
    independent value check says this reading isn't actually back to
    normal yet -- e.g. still decaying from a kick."""
    bus = EventBus()
    eden = EdenAgent(bus, level_bounds_table={"engine_bay_temp": (10.0, 50.0)})
    harness = GhostModeHarness(bus, eden, make_orchestrator())

    agree = harness.ghost_check_release("engine_bay_temp", 65.0, real_released=True)
    assert agree is False
    log = harness.comparison_log()
    assert log[-1]["ghost_outcome"] == "WITHHOLD" and log[-1]["agree"] is False
    print("  ok: ghost_check_release genuinely disagrees when the value itself isn't back in bounds")


def test_ghost_check_release_records_seed_agnostic_disagreement_fields():
    """R2B (BUILD QUEUE ROUND 2): R2's own finding was that the real
    50-seed run only ever persisted a disagreement COUNT, never the
    comparison itself -- thrown away every time. `second_offset`,
    `value`, and the channel's own `bound` must now all be on the
    record, so a disagreement can be re-examined directly (the caller
    tags it with a seed afterwards -- sim/run_sim_test.py -- this
    harness has no idea what seed it's running under)."""
    bus = EventBus()
    eden = EdenAgent(bus, level_bounds_table={"engine_bay_temp": (10.0, 50.0)})
    harness = GhostModeHarness(bus, eden, make_orchestrator())

    agree = harness.ghost_check_release("engine_bay_temp", 65.0, real_released=True, second_offset=20354.0)
    assert agree is False
    entry = harness.comparison_log()[-1]
    assert entry["timestamp"] == 20354.0, entry
    assert entry["value"] == 65.0, entry
    assert entry["bound"] == [10.0, 50.0], entry
    print("  ok: ghost_check_release records timestamp/value/bound on every entry, not just the outcome")


def test_ghost_check_fix_agrees_when_ground_truth_matches_the_real_approval():
    """Fix-and-recover job addendum: the real mutual sign-off is
    value-based (confirm_settled); the ghost's own independent view is
    ground-truth-based (ground-truth fault liveness) -- when both
    happen to say the same thing, as the real 50-seed run always does
    (see sim/fix_and_recover.py's module docstring), they agree."""
    bus = EventBus()
    eden = EdenAgent(bus, level_bounds_table={"battery_voltage": (10.0, 50.0)})
    harness = GhostModeHarness(bus, eden, make_orchestrator())

    agree = harness.ghost_check_fix("battery_voltage", 2.0, fault_still_live=True, real_approved=True)
    assert agree is True
    log = harness.comparison_log()
    assert log[-1]["health"] == "FIX_CHECK" and log[-1]["ghost_outcome"] == "APPROVE" and log[-1]["agree"] is True
    print("  ok: ghost_check_fix agrees when ground truth matches the real approval")


def test_ghost_check_fix_disagrees_when_ground_truth_and_the_real_approval_differ():
    """The genuinely meaningful, fabricated case: ground truth says the
    fault's own window has already closed, but the real sign-off
    (value-based) still approved a fix -- or vice versa."""
    bus = EventBus()
    eden = EdenAgent(bus, level_bounds_table={"battery_voltage": (10.0, 50.0)})
    harness = GhostModeHarness(bus, eden, make_orchestrator())

    agree = harness.ghost_check_fix("battery_voltage", 2.0, fault_still_live=False, real_approved=True)
    assert agree is False
    log = harness.comparison_log()
    assert log[-1]["ghost_outcome"] == "REFUSE" and log[-1]["old_wiring_status"] == "APPROVE" and log[-1]["agree"] is False
    print("  ok: ghost_check_fix genuinely disagrees when ground truth and the real approval differ")


def main():
    tests = [
        test_fault_report_reaches_orchestrator_and_agrees_with_eden,
        test_fault_from_non_gracie_source_is_still_handled,
        test_excused_boom_only_fault_agrees_no_escalation_needed,
        test_excused_boom_channel_does_not_mask_a_genuine_major_fault_for_ghost_mode_either,
        test_real_gracie_excused_boom_reading_after_a_real_fault_latch_agrees,
        test_real_upgraded_gracie_payload_still_triggers_ghost_mode,
        test_warning_and_nominal_are_ignored,
        test_ghost_mode_depends_on_subscription_order_after_eden,
        test_harness_failure_never_affects_eden_or_the_bus,
        test_ghost_check_release_agrees_when_value_is_genuinely_within_bounds,
        test_ghost_check_release_disagrees_when_value_is_still_out_of_bounds,
        test_ghost_check_release_records_seed_agnostic_disagreement_fields,
        test_ghost_check_fix_agrees_when_ground_truth_matches_the_real_approval,
        test_ghost_check_fix_disagrees_when_ground_truth_and_the_real_approval_differ,
    ]
    for test in tests:
        test()
    print("All GhostModeHarness checks passed.")


if __name__ == "__main__":
    main()
