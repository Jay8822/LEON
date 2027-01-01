# agents/eden_test.py
# Added 2026-10-28 — Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Checks for EdenAgent's fault-class-aware reaction (Item C), replacing
the old `if health == "FAULT": SAFE_MODE` shortcut. See agents/eden.py's
module docstring for the full mapping (NON_URGENT -> flagged/logged
only, MAJOR -> HOLD via "cmd/nav", BOOM -> SAFE_MODE via "cmd/propulsion",
unknown -> MAJOR).

Publishes synthetic "telemetry/health" payloads directly, same shape
GracieAgent.report_health() actually publishes (readings is a
{channel: {severity, causing_sense, ...}} dict) -- EDEN only cares
about what's on the bus, not who put it there, same convention
agents/ghost_mode_test.py already uses.

Run from the repo root:

    python -m agents.eden_test
"""

from agents.eden import EdenAgent
from agents.escalation_orchestrator import FaultClass
from core.bus import EventBus


def health_payload(health, readings):
    return {"system_health": health, "source": "GRACIE", "timestamp": 0, "readings": readings}


def reading(severity, causing_sense=None, excused=False, excused_by=None):
    return {"value": 0.0, "units": "u", "severity": severity, "jump": False,
            "sensor_health_fault": False, "causing_sense": causing_sense,
            "excused": excused, "excused_by": excused_by}


def make_eden(fault_class_table=None):
    bus = EventBus()
    commands = []
    bus.subscribe("cmd/nav", commands.append)
    bus.subscribe("cmd/propulsion", commands.append)
    eden = EdenAgent(bus, fault_class_table)
    return eden, commands


def test_non_urgent_flags_and_logs_only_craft_keeps_running():
    table = {"fuel_flow": {"leash_soft": FaultClass.NON_URGENT}}
    eden, commands = make_eden(table)
    eden.on_health_event(health_payload("WARNING", {"fuel_flow": reading("WARNING", "leash_soft")}))
    assert eden.status == "MONITORING", eden.status
    assert commands == [], "a non-urgent fault must never publish a command"
    print("  ok: non-urgent -- flagged and logged, no command, craft keeps running")


def test_major_commands_hold_via_cmd_nav():
    table = {"engine_bay_temp": {"leash_hard": FaultClass.MAJOR}}
    eden, commands = make_eden(table)
    eden.on_health_event(health_payload("FAULT", {"engine_bay_temp": reading("FAULT", "leash_hard")}))
    assert eden.status == "HOLD", eden.status
    assert len(commands) == 1, commands
    assert commands[0]["command"] == "NAV_ADJUST" and commands[0]["mode"] == "HOLD", commands[0]
    print("  ok: major -- HOLD via NAV_ADJUST on cmd/nav, not SAFE_MODE")


def test_boom_commands_safe_mode_via_cmd_propulsion():
    table = {"engine_bay_temp": {"level": FaultClass.BOOM}}
    eden, commands = make_eden(table)
    eden.on_health_event(health_payload("FAULT", {"engine_bay_temp": reading("FAULT", "level")}))
    assert eden.status == "SAFE_MODE", eden.status
    assert len(commands) == 1, commands
    assert commands[0]["command"] == "SAFE_MODE", commands[0]
    print("  ok: boom -- SAFE_MODE via cmd/propulsion, same path as before Item C")


def test_unknown_channel_or_sense_falls_back_to_major():
    eden, commands = make_eden()  # no table at all
    eden.on_health_event(health_payload("FAULT", {"battery_voltage": reading("FAULT", "level")}))
    assert eden.status == "HOLD", eden.status
    assert commands[0]["command"] == "NAV_ADJUST"
    print("  ok: no table entry -- unknown means major, per SPEC.md, not SAFE_MODE")


def test_cpp_python_fault_class_parity():
    """C1 (30 December 2026): the C++ port (AI Stack C++ Test Build/
    tests/test_gracie_rulebook.cpp,
    test_resolve_fault_class_falls_back_to_major_when_unstated and
    test_resolve_fault_class_passes_through_a_stated_class) checks the
    exact same (causing_sense, stated-or-not) -> expected-class cases
    as this test, against gracie_rulebook_resolve_fault_class() instead
    of classify_fault_class() (renamed from _classify 1 January 2027,
    build-queue Job 7 -- see agents/eden.py). Kept as one explicit
    table, not generated, so a
    future edit to either side's fallback rule without the other shows
    up as a diff here rather than two tests that each still pass in
    isolation. causing_sense=None (no sense to look up at all) is
    Python's equivalent of the C++ side's CausingSense::kNone."""
    cases = [
        # (causing_sense, stated_class_or_None, expected)
        (None, None, FaultClass.MAJOR),
        ("level", None, FaultClass.MAJOR),
        ("level", FaultClass.BOOM, FaultClass.BOOM),
        ("leash_soft", None, FaultClass.MAJOR),
        ("leash_soft", FaultClass.NON_URGENT, FaultClass.NON_URGENT),
        ("leash_hard", None, FaultClass.MAJOR),
        ("leash_hard", FaultClass.MAJOR, FaultClass.MAJOR),
        ("stillness", None, FaultClass.MAJOR),
        ("stillness", FaultClass.BOOM, FaultClass.BOOM),
        ("clock", None, FaultClass.MAJOR),
        ("clock", FaultClass.NON_URGENT, FaultClass.NON_URGENT),
        ("clock_repeated", None, FaultClass.MAJOR),
        ("clock_repeated", FaultClass.MAJOR, FaultClass.MAJOR),
    ]
    for sense, stated, expected in cases:
        table = {"chan": {sense: stated}} if stated is not None else {}
        eden, commands = make_eden(table)
        eden.on_health_event(health_payload("FAULT", {"chan": reading("FAULT", sense)}))
        actual = FaultClass.BOOM if commands and commands[0]["command"] == "SAFE_MODE" else (
            FaultClass.MAJOR if commands and commands[0]["command"] == "NAV_ADJUST" else FaultClass.NON_URGENT)
        assert actual == expected, f"sense={sense} stated={stated}: expected {expected}, got {actual}"
    print("  ok: C++/Python fault-class fallback table matches, case for case")


def test_worst_class_wins_across_multiple_channels_in_one_report():
    table = {
        "fuel_flow": {"leash_soft": FaultClass.NON_URGENT},
        "engine_bay_temp": {"level": FaultClass.BOOM},
    }
    eden, commands = make_eden(table)
    eden.on_health_event(health_payload("FAULT", {
        "fuel_flow": reading("WARNING", "leash_soft"),
        "engine_bay_temp": reading("FAULT", "level"),
    }))
    assert eden.status == "SAFE_MODE", eden.status
    print("  ok: the WORST class among every non-NOMINAL channel wins, not just the first one found")


def test_excused_boom_channel_stays_quiet_until_forced():
    """EDEN expected-boom-readings job (9 November 2026): a BOOM-classed
    channel GRACIE excused this cycle (excused_by set) must not trip
    SAFE_MODE on its own -- EDEN stays quiet on it (same as NOMINAL),
    leaving the owning-agent confirmation to a separate tracker. That
    tracker forces the reaction directly via react_to_fault_class() if
    confirmation fails -- proven here by calling it exactly as that
    tracker would, not by re-implementing its own logic in this test."""
    table = {"engine_bay_temp": {"level": FaultClass.BOOM}}
    eden, commands = make_eden(table)
    eden.on_health_event(health_payload(
        "WARNING", {"engine_bay_temp": reading("WARNING", "level", excused=True, excused_by="ETHAN")}
    ))
    assert eden.status == "MONITORING", eden.status
    assert commands == [], "an excused boom channel must not trigger SAFE_MODE on its own"

    eden.react_to_fault_class(FaultClass.BOOM, reason="UNCONFIRMED")
    assert eden.status == "SAFE_MODE", eden.status
    assert len(commands) == 1 and commands[0]["command"] == "SAFE_MODE"
    assert commands[0]["reason"] == "UNCONFIRMED_BOOM", commands[0]
    print("  ok: an excused boom channel stays quiet on its own; the confirmation tracker can force the reaction")


def test_excused_boom_channel_does_not_mask_a_genuinely_major_other_channel():
    """An excused BOOM channel contributes nothing to "worst" -- but a
    DIFFERENT, genuinely major channel in the SAME report must still
    win, exactly as it would if the excused channel weren't there."""
    table = {
        "engine_bay_temp": {"level": FaultClass.BOOM},
        "fuel_flow": {"leash_hard": FaultClass.MAJOR},
    }
    eden, commands = make_eden(table)
    eden.on_health_event(health_payload("FAULT", {
        "engine_bay_temp": reading("WARNING", "level", excused=True, excused_by="ETHAN"),
        "fuel_flow": reading("FAULT", "leash_hard"),
    }))
    assert eden.status == "HOLD", eden.status
    print("  ok: an excused boom channel never masks a genuinely major fault on a different channel")


def test_unexcused_boom_still_commands_safe_mode_immediately():
    """Baseline, unchanged: a BOOM-classed channel with NO excused_by
    (the ordinary, unexplained-crossing case) still goes straight to
    SAFE_MODE, exactly as before this round -- the new excused_by check
    only ever suppresses the reaction when it's actually set."""
    table = {"engine_bay_temp": {"level": FaultClass.BOOM}}
    eden, commands = make_eden(table)
    eden.on_health_event(health_payload("FAULT", {"engine_bay_temp": reading("FAULT", "level")}))
    assert eden.status == "SAFE_MODE", eden.status
    print("  ok: an unexcused boom crossing still commands SAFE_MODE immediately, unchanged")


def test_classify_fault_class_is_public_for_ghost_mode_to_reuse():
    """Build-queue Job 7 (1 January 2027, safety-case rerun): renamed
    from the original `_classify` to a public method specifically so
    `agents/ghost_mode.py` can call it directly -- the SAME real
    excusal check EDEN applies to herself, not a second, independently
    invented one. Called directly here (not just through
    on_health_event) to pin that contract: a genuinely major channel
    still resolves to MAJOR, and a report where every non-NOMINAL
    channel is an excused BOOM channel resolves to None -- "genuinely
    nothing to react to", the exact signal ghost mode now also needs."""
    table = {
        "fuel_flow": {"leash_hard": FaultClass.MAJOR},
        "engine_bay_temp": {"level": FaultClass.BOOM},
    }
    eden, _ = make_eden(table)
    assert eden.classify_fault_class(
        health_payload("FAULT", {"fuel_flow": reading("FAULT", "leash_hard")})
    ) == FaultClass.MAJOR

    assert eden.classify_fault_class(
        health_payload("WARNING", {
            "engine_bay_temp": reading("WARNING", "level", excused=True, excused_by="ETHAN"),
        })
    ) is None
    print("  ok: classify_fault_class() is directly callable and returns None when every non-NOMINAL channel is excused")


def test_confirm_settled_checks_her_own_level_bounds_copy():
    """Standard release, step 2: EDEN re-checks the CURRENT value
    against her own copy of GRACIE's level bounds, independently of
    whatever the caller believes. No bounds on file -> never
    confirms, same cautious-default pattern as "unknown -> major"."""
    bus = EventBus()
    eden = EdenAgent(bus, level_bounds_table={"battery_voltage": (10.0, 14.0)})
    assert eden.confirm_settled("battery_voltage", 12.0) is True
    assert eden.confirm_settled("battery_voltage", 20.0) is False
    assert eden.confirm_settled("unknown_channel", 12.0) is False, "no bounds on file -- cannot confirm"
    print("  ok: confirm_settled checks EDEN's own level-bounds copy, not the caller's say-so")


def test_nominal_never_escalates():
    eden, commands = make_eden()
    eden.on_health_event(health_payload("NOMINAL", {}))
    assert eden.status == "MONITORING", eden.status
    assert commands == []
    print("  ok: NOMINAL never escalates")


def test_default_empty_table_does_not_break_construction():
    """Every existing caller's unqualified EdenAgent(bus) must keep
    working -- the table defaults to {}, not a required argument."""
    bus = EventBus()
    eden = EdenAgent(bus)
    assert eden.fault_class_table == {}
    print("  ok: EdenAgent(bus) with no table still constructs cleanly, defaults to empty")


def main():
    tests = [
        test_non_urgent_flags_and_logs_only_craft_keeps_running,
        test_major_commands_hold_via_cmd_nav,
        test_boom_commands_safe_mode_via_cmd_propulsion,
        test_unknown_channel_or_sense_falls_back_to_major,
        test_cpp_python_fault_class_parity,
        test_worst_class_wins_across_multiple_channels_in_one_report,
        test_excused_boom_channel_stays_quiet_until_forced,
        test_excused_boom_channel_does_not_mask_a_genuinely_major_other_channel,
        test_unexcused_boom_still_commands_safe_mode_immediately,
        test_classify_fault_class_is_public_for_ghost_mode_to_reuse,
        test_confirm_settled_checks_her_own_level_bounds_copy,
        test_nominal_never_escalates,
        test_default_empty_table_does_not_break_construction,
    ]
    for test in tests:
        test()
    print("All EdenAgent fault-class checks passed.")


if __name__ == "__main__":
    main()
