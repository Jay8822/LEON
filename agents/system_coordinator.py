# agents/system_coordinator.py
# Updated 2026-12-30 — SPEC.md's single-use bridge: send_command() now
# spends a one-time crossing code from request_crossing(); a stuck
# crossing times out forced closed, and an unexpected failure locks the
# whole bridge shut until reopen_bridge(). Jay Pratt + AI (Claude, Anthropic).

import time
import uuid

from core.bus import EventBus
from core.logger import setup_agent_logger


class SystemCoordinator:
    """SPEC.md "SystemCoordinator — HALIA's bridge and containment
    gatekeeper" + the LLM containment rule under "HALIA": HALIA never
    reaches into an agent directly, and the bridge is single-use, one
    direction at a time, one individually-authorised crossing at a time.

    request_crossing() issues a one-time code for exactly one
    (system_name, command, parameters) request. send_command() spends
    that code to actually publish the command; the code cannot be used
    again afterwards. A code left unspent past crossing_timeout_seconds
    is a stuck crossing — check_crossing_timeout() forces it closed,
    flags it, and logs it. Any ordinary refusal (unknown/spent/mismatched
    code, or the bridge already locked) refuses just that one crossing;
    anything unexpected while checking or sending a crossing fails the
    whole bridge shut (SPEC.md: "If the coordinator fails, the door
    fails shut") until reopen_bridge() is called with a named sign-off.
    """

    def __init__(self, bus: EventBus, crossing_timeout_seconds: float):
        # crossing_timeout_seconds has no default on purpose -- SPEC.md
        # says a stuck crossing times out but gives no number. Callers
        # must supply a real (or clearly-labelled fixture) value.
        self.logger = setup_agent_logger("system_coordinator")
        self.bus = bus
        self.crossing_timeout_seconds = crossing_timeout_seconds
        self.system_status = {
            "GRACIE": {"health": "UNKNOWN", "last_update": None},
            "ETHAN": {"mode": "IDLE", "last_update": None},
            "LUNAE": {"nav_state": "UNKNOWN", "last_update": None},
            "EDEN": {"status": "UNKNOWN", "last_update": None},
        }
        self._pending_crossings = {}  # code -> {system_name, command, parameters, issued_at}
        self._spent_codes = set()
        self._bridge_locked = False
        # GRACIE reports health on "telemetry/health" for every trigger
        # (real telemetry, run_diagnostics, clear_fault) — one topic, one
        # payload shape, so every subscriber (this coordinator and EDEN)
        # sees the same thing regardless of what triggered the report.
        self.bus.subscribe("telemetry/health", self.on_health_update)
        self.bus.subscribe("navigation/update", self.on_nav_update)
        self.bus.subscribe("propulsion/update", self.on_propulsion_update)
        self.bus.subscribe("eden/status_update", self.on_eden_update)

    def on_health_update(self, payload):
        previous = self.system_status["GRACIE"]["health"]
        health = payload.get("system_health", "UNKNOWN")
        self.system_status["GRACIE"].update({
            "health": health,
            "last_update": payload.get("timestamp", time.time())
        })
        self.logger.info(f"Health update: {payload}")
        # Alert only on the transition into FAULT, not on every repeat packet.
        if health == "FAULT" and previous != "FAULT":
            self.logger.error("GRACIE FAULT detected! Notifying HALIA.")
            self.bus.publish("halia/alert", {"message": "GRACIE FAULT detected!"})

    def on_nav_update(self, payload):
        self.system_status["LUNAE"].update({
            "nav_state": payload.get("nav_state", "UNKNOWN"),
            "last_update": payload.get("timestamp", time.time())
        })
        self.logger.info(f"Navigation update: {payload}")

    def on_propulsion_update(self, payload):
        self.system_status["ETHAN"].update({
            "mode": payload.get("mode", "IDLE"),
            "last_update": payload.get("timestamp", time.time())
        })
        self.logger.info(f"Propulsion update: {payload}")

    def on_eden_update(self, payload):
        self.system_status["EDEN"].update({
            "status": payload.get("status", "UNKNOWN"),
            "last_update": payload.get("timestamp", time.time())
        })
        self.logger.info(f"EDEN update: {payload}")

    def get_status(self):
        self.logger.info(f"Status queried: {self.system_status}")
        return self.system_status

    # --- the single-use bridge ------------------------------------------

    def request_crossing(self, system_name, command, parameters=None):
        """Issue a one-time code authorising exactly one crossing for
        this (system_name, command, parameters). Returns None, refused,
        if the bridge is locked shut."""
        if self._bridge_locked:
            self.logger.error(
                f"Crossing refused for {system_name}/{command}: bridge is locked shut."
            )
            return None
        code = uuid.uuid4().hex
        self._pending_crossings[code] = {
            "system_name": system_name,
            "command": command,
            "parameters": parameters or {},
            "issued_at": time.time(),
        }
        self.logger.info(f"Crossing authorised: code={code} for {system_name}/{command}")
        return code

    def send_command(self, code, system_name, command, parameters=None):
        """Spend a one-time code to let exactly one crossing through.
        An ordinary refusal (unknown/spent/mismatched code, bridge
        already locked) refuses only this crossing. Anything unexpected
        while checking or publishing it fails the whole bridge shut."""
        try:
            if self._bridge_locked:
                raise ValueError("bridge is locked shut")
            crossing = self._pending_crossings.get(code)
            if crossing is None:
                reason = "already spent" if code in self._spent_codes else "unknown code"
                raise ValueError(f"crossing code refused ({reason})")
            if (crossing["system_name"] != system_name
                    or crossing["command"] != command
                    or crossing["parameters"] != (parameters or {})):
                raise ValueError("crossing does not match the authorised request")
        except ValueError as e:
            self.logger.error(
                f"Crossing refused: code={code} system={system_name} command={command}: {e}"
            )
            return False
        except Exception:
            self.logger.exception(
                f"Crossing check failed unexpectedly for code={code}; locking the bridge shut."
            )
            self._lock_bridge()
            return False

        # Spend the code before publishing -- used exactly once, win or
        # lose, the instant it is let through. No retry on the same code.
        del self._pending_crossings[code]
        self._spent_codes.add(code)

        try:
            topic = f"{system_name.lower()}/command"
            payload = {"command": command, "parameters": parameters or {}}
            self.logger.info(
                f"Crossing used: code={code}; sending {command} to {system_name} "
                f"with params {parameters}"
            )
            self.bus.publish(topic, payload)
        except Exception:
            self.logger.exception(
                f"Crossing send failed unexpectedly for code={code}; locking the bridge shut."
            )
            self._lock_bridge()
            return False
        return True

    def check_crossing_timeout(self, code, elapsed_seconds):
        """Diagnostics-tick step (SPEC.md: the coordinator "runs
        consistent diagnostics every few minutes"). A pending crossing
        left unused longer than crossing_timeout_seconds is stuck --
        force it closed, flag it for investigation, and log it.
        elapsed_seconds is supplied by the caller, not read from a wall
        clock here, the same convention EscalationOrchestrator's own
        timeout checks use, so this stays deterministic to test. Returns
        True if this call closed a stuck crossing, False otherwise
        (nothing pending under this code, or it hasn't timed out yet)."""
        crossing = self._pending_crossings.get(code)
        if crossing is None or elapsed_seconds < self.crossing_timeout_seconds:
            return False
        del self._pending_crossings[code]
        self._spent_codes.add(code)
        self.logger.error(
            f"STUCK CROSSING forced closed: code={code} for "
            f"{crossing['system_name']}/{crossing['command']} "
            f"(elapsed {elapsed_seconds}s >= {self.crossing_timeout_seconds}s timeout) "
            "-- flagged for investigation."
        )
        self.bus.publish("halia/alert", {
            "message": (
                f"Stuck crossing forced closed and flagged for investigation: "
                f"{crossing['system_name']}/{crossing['command']} (code={code})"
            ),
        })
        return True

    def _lock_bridge(self):
        self._bridge_locked = True
        self.logger.error(
            "BRIDGE FAILED SHUT -- no crossings until a crew or ground-control "
            "sign-off reopens it."
        )

    def reopen_bridge(self, signed_off_by):
        """SPEC.md: "only a crew or ground control sign-off reopens it."
        No sign-off ledger exists in this codebase yet (that is
        EscalationOrchestrator's four-way sign-off work, separate and
        unmerged) -- this is a stand-in that at least requires a named,
        logged authority instead of a bare reset, so a locked bridge
        can't silently reopen itself."""
        if not signed_off_by:
            raise ValueError("reopening the bridge requires a named crew or ground-control sign-off")
        self._bridge_locked = False
        self.logger.info(f"Bridge reopened by sign-off: {signed_off_by}")
