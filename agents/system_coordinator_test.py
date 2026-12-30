# agents/system_coordinator_test.py
# Added 2026-12-30 — Jay Pratt + AI (Claude, Anthropic).
"""Tests for SystemCoordinator's single-use bridge (SPEC.md "SystemCoordinator
— HALIA's bridge and containment gatekeeper" + the "LLM containment rule"
under HALIA): a one-time crossing code, a stuck crossing forced closed by
timeout, and an unexpected failure locking the whole bridge shut.

Run from the repo root:

    python -m agents.system_coordinator_test
"""

from agents.halia import HaliaAgent
from agents.system_coordinator import SystemCoordinator
from core.bus import EventBus

CROSSING_TIMEOUT_SECONDS = 5.0  # fixture value, not real hardware timing


def make_coordinator(timeout=CROSSING_TIMEOUT_SECONDS):
    bus = EventBus()
    return SystemCoordinator(bus, timeout), bus


def test_crossing_code_lets_exactly_one_command_through():
    coordinator, bus = make_coordinator()
    received = []
    bus.subscribe("gracie/command", received.append)

    code = coordinator.request_crossing("gracie", "run_diagnostics")
    assert code is not None
    sent = coordinator.send_command(code, "gracie", "run_diagnostics")
    assert sent is True
    assert len(received) == 1
    assert received[0]["command"] == "run_diagnostics"


def test_spent_code_cannot_be_reused():
    coordinator, bus = make_coordinator()
    received = []
    bus.subscribe("gracie/command", received.append)

    code = coordinator.request_crossing("gracie", "run_diagnostics")
    assert coordinator.send_command(code, "gracie", "run_diagnostics") is True
    # Second use of the same, now-spent code: refused, nothing new published.
    second = coordinator.send_command(code, "gracie", "run_diagnostics")
    assert second is False
    assert len(received) == 1, "a spent code must not let a second crossing through"


def test_unknown_code_is_refused():
    coordinator, bus = make_coordinator()
    received = []
    bus.subscribe("ethan/command", received.append)

    sent = coordinator.send_command("never-issued", "ethan", "run_diagnostics")
    assert sent is False
    assert received == []


def test_mismatched_request_is_refused():
    coordinator, bus = make_coordinator()
    received = []
    bus.subscribe("ethan/command", received.append)

    code = coordinator.request_crossing("gracie", "run_diagnostics")
    # Same code, different target -- the crossing was authorised for
    # gracie/run_diagnostics only.
    sent = coordinator.send_command(code, "ethan", "run_diagnostics")
    assert sent is False
    assert received == []
    # The original, correctly-matched use still works -- a mismatch
    # doesn't burn the code for the request it was actually issued for.
    assert coordinator.send_command(code, "gracie", "run_diagnostics") is True


def test_crossing_not_yet_timed_out_stays_pending():
    coordinator, bus = make_coordinator(timeout=5.0)
    code = coordinator.request_crossing("gracie", "run_diagnostics")
    closed = coordinator.check_crossing_timeout(code, elapsed_seconds=4.9)
    assert closed is False
    # Still usable -- the timeout hasn't forced it closed.
    assert coordinator.send_command(code, "gracie", "run_diagnostics") is True


def test_stuck_crossing_is_forced_closed_by_timeout():
    coordinator, bus = make_coordinator(timeout=5.0)
    alerts = []
    bus.subscribe("halia/alert", alerts.append)

    code = coordinator.request_crossing("gracie", "run_diagnostics")
    closed = coordinator.check_crossing_timeout(code, elapsed_seconds=5.0)
    assert closed is True
    assert alerts and "Stuck crossing" in alerts[0]["message"]

    # Forced closed means spent, not just dropped -- using it afterwards
    # is refused exactly like any other already-spent code.
    sent = coordinator.send_command(code, "gracie", "run_diagnostics")
    assert sent is False

    # A second timeout check on the same (now-gone) code is a no-op,
    # not a second alert.
    again = coordinator.check_crossing_timeout(code, elapsed_seconds=99.0)
    assert again is False
    assert len(alerts) == 1


def test_locked_bridge_refuses_new_crossings():
    coordinator, bus = make_coordinator()
    coordinator._lock_bridge()
    assert coordinator.request_crossing("gracie", "run_diagnostics") is None


def test_unexpected_failure_locks_bridge_shut_until_reopened():
    coordinator, bus = make_coordinator()

    def boom(topic, payload):
        raise RuntimeError("simulated bus failure")

    bus.publish = boom  # simulate the coordinator itself failing mid-crossing

    code = coordinator.request_crossing("gracie", "run_diagnostics")
    assert code is not None
    sent = coordinator.send_command(code, "gracie", "run_diagnostics")
    assert sent is False, "an unexpected failure must not be reported as success"

    # The whole bridge is shut now, not just this one crossing.
    assert coordinator.request_crossing("gracie", "run_diagnostics") is None

    # Only a named sign-off reopens it.
    try:
        coordinator.reopen_bridge(None)
        assert False, "reopening with no named sign-off must be refused"
    except ValueError:
        pass
    assert coordinator.request_crossing("gracie", "run_diagnostics") is None

    coordinator.reopen_bridge("ground control")
    assert coordinator.request_crossing("gracie", "run_diagnostics") is not None


def test_halia_send_system_command_uses_one_time_crossing():
    bus = EventBus()
    coordinator = SystemCoordinator(bus, CROSSING_TIMEOUT_SECONDS)
    halia = HaliaAgent(bus, coordinator)
    received = []
    bus.subscribe("ethan/command", received.append)

    result = halia.send_system_command("ethan", "run_diagnostics")
    assert "sent to ethan" in result
    assert len(received) == 1

    # The code HALIA was issued and spent is gone -- replaying the same
    # crossing by hand afterwards is refused, same as any other reuse.
    stale_codes = list(coordinator._spent_codes)
    assert stale_codes, "HaliaAgent must have actually spent a crossing code"
    assert coordinator.send_command(stale_codes[0], "ethan", "run_diagnostics") is False


def main():
    tests = [
        test_crossing_code_lets_exactly_one_command_through,
        test_spent_code_cannot_be_reused,
        test_unknown_code_is_refused,
        test_mismatched_request_is_refused,
        test_crossing_not_yet_timed_out_stays_pending,
        test_stuck_crossing_is_forced_closed_by_timeout,
        test_locked_bridge_refuses_new_crossings,
        test_unexpected_failure_locks_bridge_shut_until_reopened,
        test_halia_send_system_command_uses_one_time_crossing,
    ]
    for test in tests:
        test()
        print(f"  ok: {test.__name__}")
    print(f"All {len(tests)} SystemCoordinator bridge checks passed.")


if __name__ == "__main__":
    main()
