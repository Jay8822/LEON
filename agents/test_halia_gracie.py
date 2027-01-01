# agents/test_halia_gracie.py
# Updated 2027-01-01 — BUILD QUEUE ROUND 2, R1: GracieAgent(bus) and
# process_telemetry(TelemetryPacket(...)) both predate GRACIE's
# any-sensor rewrite (2026-10-25, agents/gracie.py) -- the class now
# requires a rule book (agents/gracie_rulebook.py) at construction and
# is driven by process_readings({channel: value}, timestamp), not the
# old fixed temp_c/radiation TelemetryPacket (a different, unrelated
# shape from LUNAE's own TelemetryPacket -- GRACIE never read that
# one, see agents/gracie.py's own module docstring point 2). Also
# fixed: this file defined no `test_` function, so pytest collected it
# (matches the test_*.py glob) but silently ran zero checks from it --
# neither of the two bugs above ever surfaced here. The SAFE_MODE
# assertions are also now HOLD/cmd/nav: EDEN's fault-class-aware
# rewrite (2026-10-28, Item C) replaced the old unconditional
# "any FAULT -> SAFE_MODE" reaction with one keyed off each channel's
# ChannelRule fault class, defaulting to MAJOR/HOLD when none is
# stated (SPEC.md: unknown means major) -- this fixture states none,
# same as leaving it genuinely unspecified rather than inventing a
# BOOM classification nobody asked for. Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""End-to-end check: crew message -> HALIA -> coordinator -> GRACIE -> alert,
and that EDEN reacts identically whether GRACIE's FAULT report was triggered
by telemetry or by a "run diagnostic" command.

Run from the repo root:

    python -m agents.test_halia_gracie
"""

import time

from agents.eden import EdenAgent
from agents.gracie import GracieAgent
from agents.gracie_rulebook import ChannelRule
from agents.halia import HaliaAgent
from agents.system_coordinator import SystemCoordinator
from core.bus import EventBus

# Fixture rule book -- arbitrary, clearly-labelled test values (same
# "no invented numbers" discipline as agents/gracie_test.py's own
# fixtures), not real spacecraft thresholds. No fault class stated for
# either sense (level_fault_class=None) -- deliberately: see the
# module header above.
_FIXTURE_LIMITS = dict(
    jump_limit=1_000.0,
    leash_window_seconds=10.0, leash_slope_limit=1_000.0,
    leash_soft_duration_seconds=1_000.0, leash_hard_duration_seconds=1_000.0,
    stuck_window_seconds=10.0, min_normal_noise=0.0,
    level_fault_class=None, jump_fault_class=None, leash_soft_fault_class=None,
    leash_hard_fault_class=None, stillness_fault_class=None,
    clock_fault_class=None, clock_repeated_fault_class=None,
    clock_fault_repeat_count=3, clock_fault_repeat_window_seconds=60.0,
)
RULE_BOOK = {
    "temp_c": ChannelRule(name="temp_c", units="C", level_high=55.0, level_low=-20.0, **_FIXTURE_LIMITS),
    "radiation": ChannelRule(name="radiation", units="rad", level_high=40.0, level_low=0.0, **_FIXTURE_LIMITS),
}


def test_crew_message_to_gracie_to_eden_end_to_end():
    bus = EventBus()
    coordinator = SystemCoordinator(bus, crossing_timeout_seconds=5.0)  # fixture value, not real hardware timing
    halia = HaliaAgent(bus, coordinator)
    gracie = GracieAgent(bus, RULE_BOOK)
    eden = EdenAgent(bus)
    bus.subscribe("telemetry/health", eden.on_health_event)

    alerts = []
    commands = []
    bus.subscribe("halia/alert", alerts.append)
    bus.subscribe("cmd/nav", commands.append)
    bus.subscribe("crew/response", lambda p: print(f"HALIA -> {p['to']}: {p['response']}"))

    # Telemetry bad enough to trip a FAULT (temp_c over level_high):
    # must alert HALIA *and* make EDEN command a HOLD (MAJOR -- this
    # fixture's rule book states no fault class, so it falls back to
    # MAJOR, not BOOM/SAFE_MODE; see module header).
    gracie.process_readings({"temp_c": 60, "radiation": 45}, int(time.time()))
    assert gracie.health_state == "FAULT", gracie.health_state
    assert alerts, "FAULT did not propagate to halia/alert"
    assert commands and commands[-1]["command"] == "NAV_ADJUST" and commands[-1]["mode"] == "HOLD", \
        "telemetry-triggered FAULT did not make EDEN command a HOLD"
    print(f"Alert received: {alerts[0]}")
    print(f"EDEN command (telemetry path): {commands[-1]}")

    # Now trigger the SAME still-latched FAULT via the command path
    # (what "run diagnostic on gracie" does) instead of new telemetry.
    # Before the 2026-07-27 fix, this reported to a topic only the
    # coordinator watched, so EDEN never saw it and never re-issued
    # its command here.
    commands.clear()
    bus.publish("crew/message", {
        "from": "James Pratt",
        "message": "run diagnostic on gracie"
    })
    assert commands and commands[-1]["command"] == "NAV_ADJUST" and commands[-1]["mode"] == "HOLD", \
        "run_diagnostics path did not reach EDEN the way telemetry did"
    print(f"EDEN command (run_diagnostics path): {commands[-1]}")

    print(f"Coordinator status: {coordinator.get_status()['GRACIE']}")
    print("End-to-end check passed.")


def main():
    test_crew_message_to_gracie_to_eden_end_to_end()


if __name__ == "__main__":
    main()