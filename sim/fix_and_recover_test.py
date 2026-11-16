# sim/fix_and_recover_test.py
# Added 2026-11-16 -- Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Checks for FixAndRecover (fix-and-recover job, "BUILD THE BACKUP
BATTERY SWITCH"). Fakes gracie/eden with exactly the surface this
class reads/calls (_last_readings, fault_class_table, confirm_settled)
-- same minimal-fake convention as sim/standard_release_test.py.

Run from the repo root:

    python -m sim.fix_and_recover_test
"""
from agents.escalation_orchestrator import FaultClass
from sim.fix_and_recover import FixAndRecover


class FakeGracie:
    def __init__(self):
        self._last_readings = {}


class FakeEden:
    def __init__(self, fault_class_table, confirms):
        self.fault_class_table = fault_class_table
        self._confirms = confirms  # bool, or a callable(channel, value) -> bool
        self.confirm_calls = []

    def confirm_settled(self, channel, value):
        self.confirm_calls.append((channel, value))
        if callable(self._confirms):
            return self._confirms(channel, value)
        return self._confirms


def reading(severity, causing_sense=None, value=0.0):
    return {"severity": severity, "causing_sense": causing_sense, "value": value}


def test_fix_approved_and_works_then_releases_and_rechecks_clean():
    gracie = FakeGracie()
    eden = FakeEden({"battery_voltage": {"level": FaultClass.MAJOR}}, confirms=lambda ch, v: v == 10.0)
    faults = [{"name": "dying_battery", "channel": "battery_voltage", "start_s": 0, "end_s": 50, "kind": "dying_battery"}]
    fix_list = {"dying_battery": "switch_to_backup_battery"}
    recovered_values = {"battery_voltage": [10.0] * 20}
    tracker = FixAndRecover(gracie, eden, faults, fix_list, recovered_values, recheck_time_seconds=10.0)

    gracie._last_readings["battery_voltage"] = reading("FAULT", "level", value=2.0)
    tracker.tick(0)
    outcomes = [e["outcome"] for e in tracker.question_log()]
    assert outcomes == ["proposed", "signed_off", "fix_applied"], outcomes
    assert tracker.recovered_value("battery_voltage", 0) == 10.0

    # sim/run_sim_test.py's own loop would now feed this recovered
    # reading back into GracieAgent; StandardRelease eventually
    # releases it once settled -- simulate just the release itself.
    gracie._last_readings["battery_voltage"] = reading("NOMINAL", None, value=10.0)
    tracker.tick(1)
    assert tracker.released_this_tick == [("battery_voltage", 10.0)]
    assert [e["outcome"] for e in tracker.question_log()][-1] == "released"

    for t in range(2, 12):  # deadline = 1 + 10 = 11
        tracker.tick(t)
    assert [e["outcome"] for e in tracker.question_log()][-1] == "recheck_passed"
    print("  ok: fix approved, applied, released, and the re-check passes clean")


def test_fix_refused_when_not_on_the_list():
    gracie = FakeGracie()
    eden = FakeEden({"attitude_rate": {"stillness": FaultClass.MAJOR}}, confirms=False)
    faults = [{"name": "stuck_sensor", "channel": "attitude_rate", "start_s": 0, "end_s": 50, "kind": "stuck_sensor"}]
    fix_list = {"stuck_sensor": None}
    tracker = FixAndRecover(gracie, eden, faults, fix_list, recovered_values={}, recheck_time_seconds=5.0)

    gracie._last_readings["attitude_rate"] = reading("FAULT", "stillness", value=1.0)
    tracker.tick(0)
    outcomes = [e["outcome"] for e in tracker.question_log()]
    assert outcomes == ["proposed", "refused_not_on_list"], outcomes
    assert tracker.recovered_value("attitude_rate", 0) is None
    print("  ok: a fault with no listed fix is refused, never applied")


def test_fix_refused_when_readings_dont_match_the_fault():
    """EDEN's own side of the mutual sign-off can say no even though
    the fix IS on the list -- a stale FAULT latch whose current
    reading is actually already fine must not get "fixed."""
    gracie = FakeGracie()
    eden = FakeEden({"battery_voltage": {"level": FaultClass.MAJOR}}, confirms=True)
    faults = [{"name": "dying_battery", "channel": "battery_voltage", "start_s": 0, "end_s": 50, "kind": "dying_battery"}]
    fix_list = {"dying_battery": "switch_to_backup_battery"}
    tracker = FixAndRecover(gracie, eden, faults, fix_list, recovered_values={"battery_voltage": [10.0]},
                             recheck_time_seconds=5.0)

    gracie._last_readings["battery_voltage"] = reading("FAULT", "level", value=10.0)
    tracker.tick(0)
    outcomes = [e["outcome"] for e in tracker.question_log()]
    assert outcomes == ["proposed", "refused_readings_dont_match"], outcomes
    assert tracker.recovered_value("battery_voltage", 0) is None
    print("  ok: a fix is refused when the current reading doesn't actually match the fault")


def test_fix_fails_when_the_backup_is_also_bad():
    """The sim variant Jay asked for (item 5): the switch happens, but
    the recovered series is ITSELF still bad -- caught immediately,
    not after a timeout, since the recovered series is known ground
    truth."""
    gracie = FakeGracie()
    eden = FakeEden({"battery_voltage": {"level": FaultClass.MAJOR}}, confirms=lambda ch, v: v == 10.0)
    faults = [{"name": "dying_battery", "channel": "battery_voltage", "start_s": 0, "end_s": 50, "kind": "dying_battery"}]
    fix_list = {"dying_battery": "switch_to_backup_battery"}
    recovered_values = {"battery_voltage": [2.0] * 10}  # the "backup" reads just as bad
    tracker = FixAndRecover(gracie, eden, faults, fix_list, recovered_values, recheck_time_seconds=5.0)

    gracie._last_readings["battery_voltage"] = reading("FAULT", "level", value=2.0)
    tracker.tick(0)
    outcomes = [e["outcome"] for e in tracker.question_log()]
    assert outcomes == ["proposed", "signed_off", "fix_failed_passed_to_human"], outcomes
    assert tracker.recovered_value("battery_voltage", 0) == 2.0, "stays on the (bad) backup -- never switches back"

    for t in range(1, 10):  # never retried, however long it stays latched
        gracie._last_readings["battery_voltage"] = reading("FAULT", "level", value=2.0)
        tracker.tick(t)
    outcomes = [e["outcome"] for e in tracker.question_log()]
    assert outcomes.count("proposed") == 1, "a failed fix must never be re-proposed"
    print("  ok: a fix that fails (the backup is also bad) stays held, never retried")


def test_recheck_refaulted_closes_the_window_early():
    gracie = FakeGracie()
    eden = FakeEden({"battery_voltage": {"level": FaultClass.MAJOR}}, confirms=lambda ch, v: v == 10.0)
    faults = [{"name": "dying_battery", "channel": "battery_voltage", "start_s": 0, "end_s": 50, "kind": "dying_battery"}]
    fix_list = {"dying_battery": "switch_to_backup_battery"}
    recovered_values = {"battery_voltage": [10.0] * 20}
    tracker = FixAndRecover(gracie, eden, faults, fix_list, recovered_values, recheck_time_seconds=10.0)

    gracie._last_readings["battery_voltage"] = reading("FAULT", "level", value=2.0)
    tracker.tick(0)  # proposed, signed_off, fix_applied
    gracie._last_readings["battery_voltage"] = reading("NOMINAL", None, value=10.0)
    tracker.tick(1)  # released -- re-check window opens, deadline = 1 + 10 = 11

    gracie._last_readings["battery_voltage"] = reading("FAULT", "level", value=2.0)
    tracker.tick(5)  # re-faults partway through the window
    outcomes = [e["outcome"] for e in tracker.question_log()]
    assert outcomes[-1] == "recheck_refaulted", outcomes
    print("  ok: a channel that re-faults during its own re-check window is logged, window closes early")


def test_other_channel_flag_during_recheck_logged_for_review():
    gracie = FakeGracie()
    eden = FakeEden({"battery_voltage": {"level": FaultClass.MAJOR}}, confirms=lambda ch, v: v == 10.0)
    faults = [{"name": "dying_battery", "channel": "battery_voltage", "start_s": 0, "end_s": 50, "kind": "dying_battery"}]
    fix_list = {"dying_battery": "switch_to_backup_battery"}
    recovered_values = {"battery_voltage": [10.0] * 20}
    tracker = FixAndRecover(gracie, eden, faults, fix_list, recovered_values, recheck_time_seconds=10.0)

    gracie._last_readings["battery_voltage"] = reading("FAULT", "level", value=2.0)
    gracie._last_readings["thrust"] = reading("NOMINAL", None, value=0.0)
    tracker.tick(0)
    gracie._last_readings["battery_voltage"] = reading("NOMINAL", None, value=10.0)
    tracker.tick(1)  # released, re-check window opens (deadline 11)

    gracie._last_readings["thrust"] = reading("FAULT", "leash_hard", value=99.0)
    tracker.tick(5)
    entries = [e for e in tracker.question_log() if e["outcome"] == "possibly_caused_by_fix"]
    assert len(entries) == 1 and entries[0]["channel"] == "battery_voltage" and entries[0]["other_channel"] == "thrust", entries

    tracker.tick(6)  # staying flagged -- the edge already fired, not logged again
    entries = [e for e in tracker.question_log() if e["outcome"] == "possibly_caused_by_fix"]
    assert len(entries) == 1, entries
    print("  ok: another channel's new flag during the re-check window is logged for review, once")


def test_boom_classed_channel_is_never_tracked_here():
    gracie = FakeGracie()
    eden = FakeEden({"engine_bay_temp": {"level": FaultClass.BOOM}}, confirms=False)
    faults = [{"name": "bad_engine_burn", "channel": "engine_bay_temp", "start_s": 0, "end_s": 50, "kind": "bad_engine_burn"}]
    fix_list = {"bad_engine_burn": "some_fix"}  # even if listed, boom never reaches this mechanism
    tracker = FixAndRecover(gracie, eden, faults, fix_list, recovered_values={}, recheck_time_seconds=5.0)

    gracie._last_readings["engine_bay_temp"] = reading("FAULT", "level", value=99.0)
    tracker.tick(0)
    assert tracker.question_log() == []
    print("  ok: a boom-classed channel is never proposed a fix by this mechanism")


def test_warning_only_latch_is_never_proposed_a_fix():
    gracie = FakeGracie()
    eden = FakeEden({"fuel_flow": {"leash_soft": FaultClass.NON_URGENT}}, confirms=False)
    faults = [{"name": "noisy_sensor", "channel": "fuel_flow", "start_s": 0, "end_s": 50, "kind": "noisy_sensor"}]
    fix_list = {"noisy_sensor": "some_fix"}
    tracker = FixAndRecover(gracie, eden, faults, fix_list, recovered_values={}, recheck_time_seconds=5.0)

    gracie._last_readings["fuel_flow"] = reading("WARNING", "leash_soft", value=1.0)
    tracker.tick(0)
    assert tracker.question_log() == []
    print("  ok: a merely-logged WARNING is never proposed a fix -- only a real FAULT latch is")


def test_no_ground_truth_fault_is_never_proposed_a_fix():
    """A background false alarm (latched FAULT with nothing actually
    planted there) has no fault instance behind it at all -- nothing
    to look a fix up for."""
    gracie = FakeGracie()
    eden = FakeEden({"fuel_flow": {"leash_hard": FaultClass.MAJOR}}, confirms=False)
    tracker = FixAndRecover(gracie, eden, faults=[], fix_list={}, recovered_values={}, recheck_time_seconds=5.0)

    gracie._last_readings["fuel_flow"] = reading("FAULT", "leash_hard", value=1.0)
    tracker.tick(0)
    assert tracker.question_log() == []
    print("  ok: a FAULT with no ground-truth fault behind it is never proposed a fix")


def test_fix_checks_this_tick_reports_the_signoff_decision():
    """sim/run_sim_test.py's loop reads this to drive GhostModeHarness.
    ghost_check_fix() -- reset every tick() call, not accumulated."""
    gracie = FakeGracie()
    eden = FakeEden({"battery_voltage": {"level": FaultClass.MAJOR}}, confirms=lambda ch, v: v == 10.0)
    faults = [{"name": "dying_battery", "channel": "battery_voltage", "start_s": 0, "end_s": 50, "kind": "dying_battery"}]
    fix_list = {"dying_battery": "switch_to_backup_battery"}
    recovered_values = {"battery_voltage": [10.0] * 10}
    tracker = FixAndRecover(gracie, eden, faults, fix_list, recovered_values, recheck_time_seconds=5.0)

    gracie._last_readings["battery_voltage"] = reading("FAULT", "level", value=2.0)
    tracker.tick(0)
    assert tracker.fix_checks_this_tick == [
        {"channel": "battery_voltage", "value": 2.0, "fault_still_live": True, "real_approved": True}
    ], tracker.fix_checks_this_tick

    gracie._last_readings["battery_voltage"] = reading("NOMINAL", None, value=10.0)
    tracker.tick(1)
    assert tracker.fix_checks_this_tick == []
    print("  ok: fix_checks_this_tick reports exactly this tick's sign-off decision, reset every call")


def main():
    tests = [
        test_fix_approved_and_works_then_releases_and_rechecks_clean,
        test_fix_refused_when_not_on_the_list,
        test_fix_refused_when_readings_dont_match_the_fault,
        test_fix_fails_when_the_backup_is_also_bad,
        test_recheck_refaulted_closes_the_window_early,
        test_other_channel_flag_during_recheck_logged_for_review,
        test_boom_classed_channel_is_never_tracked_here,
        test_warning_only_latch_is_never_proposed_a_fix,
        test_no_ground_truth_fault_is_never_proposed_a_fix,
        test_fix_checks_this_tick_reports_the_signoff_decision,
    ]
    for test in tests:
        test()
    print("All FixAndRecover checks passed.")


if __name__ == "__main__":
    main()
