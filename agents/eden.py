# agents/eden.py
# Updated 2026-10-28 — fault-class-aware reaction, replacing the legacy
# "any FAULT -> SAFE_MODE" shortcut (Item C). Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Item C (28 October 2026): replaces on_health_event's old `if
health == "FAULT": SAFE_MODE` with a reaction based on the actual
fault's class (SPEC.md's GRACIE "Fault class" bullet and "EDEN"
section, applied exactly as corrected and approved -- see
Ccode update.txt, "JAY'S ANSWERS TO ITEM C"):

- NON_URGENT: flagged and logged only -- `status` stays "MONITORING",
  no command published, the craft keeps running (SPEC.md's Fault
  lifecycle section already said this; the bug was that the code
  never implemented it).
- MAJOR: `status = "HOLD"`, commands LUNAE via the existing
  NAV_ADJUST/"cmd/nav" path (same CommandPacket shape EDEN already
  uses for SAFE_MODE, just a different command/topic -- confirmed
  working, not new plumbing: see agents/lunae.py's on_nav_command).
- BOOM: `status = "SAFE_MODE"`, same "cmd/propulsion" SAFE_MODE
  command as before -- now reserved for boom faults only. EDEN's job
  here is only to issue that command; the four-way, no-retest-ladder
  sign-off BOOM also requires (SPEC.md's Sign-off rules) is a
  SEPARATE mechanism (`agents/escalation_orchestrator.py`, already
  built, "not wired into agents" per its own status line) -- not
  driven from inside this file, which is deliberately not a bigger
  architectural change than Jay asked for this round.
- Unknown (no table entry for the reporting channel+sense): MAJOR,
  per SPEC.md's "if the fault class is unknown, treat it as major" --
  same rule GRACIE's own rule book follows.

EDEN's own fault-class table covers GRACIE's real table only, this
round (point 2 of Jay's approval) -- no fabricated rule sets for
ETHAN, LUNAE or HALIA, none of which have a real one yet.

NOT done here, a deliberate scope boundary, not an oversight:
validating a report against her OWN tighter tolerances (SPEC.md:
"Validates each report against the reporting agent's rules AND her
own parameters") -- Jay left this as a choice between bundling it in
or making it its own round; flagged to him as its own, separate round
(a genuinely different mechanism, with its own real design
questions), not built here.
"""

import time
from typing import Dict, Optional, Tuple

from core.bus import EventBus
from core.logger import setup_agent_logger
from core.schemas import CommandPacket
from agents.escalation_orchestrator import FaultClass

# Hold -> Hold course -> Safe mode, mildest to most serious (SPEC.md
# "Ship safe states") -- used to pick the WORST class among every
# channel currently at WARNING/FAULT in one report, not just whichever
# channel happens to iterate first.
_FAULT_CLASS_RANK = {FaultClass.NON_URGENT: 0, FaultClass.MAJOR: 1, FaultClass.BOOM: 2}


class EdenAgent:
    def __init__(self, bus: EventBus, fault_class_table: Optional[Dict[str, Dict[str, FaultClass]]] = None,
                 level_bounds_table: Optional[Dict[str, Tuple[float, float]]] = None):
        self.logger = setup_agent_logger("eden")
        self.bus = bus
        self.bus.subscribe("eden/command", self.on_command)
        self.status = "IDLE"
        # channel -> sense ("level"/"leash_soft"/"leash_hard"/
        # "stillness", matching agents/gracie.py's own causing_sense
        # vocabulary directly, no translation needed) -> FaultClass.
        # Empty by default so every existing caller's unqualified
        # EdenAgent(bus) keeps working -- an empty/missing lookup
        # always falls back to MAJOR, never NON_URGENT or BOOM.
        self.fault_class_table = fault_class_table or {}
        # Standard release (fault-clearing job, 9 November 2026):
        # channel -> (level_low, level_high), a SEPARATE, similarly
        # narrow copy of GRACIE's rule book -- same "her own copy
        # covers only what she needs so far" discipline as fault_
        # class_table above, not the whole ChannelRule. Used only by
        # confirm_settled() below; empty by default, same backward-
        # compatible convention as fault_class_table.
        self.level_bounds_table = level_bounds_table or {}

    def send_status_update(self):
        payload = {
            "status": self.status,
            "timestamp": int(time.time())
        }
        self.logger.info(f"Status update: {payload}")  # <-- Logging instead of print!
        self.bus.publish("eden/status_update", payload)

    def on_command(self, payload):
        command = payload.get("command")
        self.logger.info(f"Received command: {command} with payload {payload}")
        if command == "run_diagnostics":
            self.logger.info("Running diagnostics")
            self.status = "DIAGNOSTIC"
            self.send_status_update()
            # Simulate diagnostic done
            self.status = "NOMINAL"
            self.send_status_update()
        elif command == "set_mode":
            mode = payload.get("parameters", {}).get("mode")
            if mode:
                self.status = mode
                self.logger.info(f"Mode set to: {mode}")
                self.send_status_update()

    def classify_fault_class(self, payload) -> Optional[FaultClass]:
        """The WORST fault class among every channel in this report
        currently at WARNING or FAULT -- not just the first one found,
        since more than one channel can be non-NOMINAL in the same
        report. Falls back to MAJOR wherever a channel's causing_sense
        has no entry in her table (SPEC.md: unknown means major).

        Renamed from the original `_classify` (public now, no leading
        underscore) 1 January 2027 (BUILD QUEUE FROM THE SAFETY CASE,
        Job 7, ghost-excusal-awareness): `agents/ghost_mode.py` now
        calls this directly, as the SAME real excusal check EDEN uses
        on herself, rather than inventing a second one. Zero behaviour
        change -- same method, same body, just a second real caller.

        EDEN expected-boom-readings job (9 November 2026): a BOOM-
        classed channel GRACIE excused this cycle (report's new
        excused field -- true regardless of whether an owner is also
        known; excused_by separately carries the owner, if any, for
        the confirmation tracker to use) contributes nothing here --
        not an
        immediate SAFE_MODE, same as if it were NOMINAL. A separate,
        external confirmation tracker (sim/expected_cause_
        confirmation.py) watches the SAME "telemetry/health" traffic
        and asks the owning agent; it calls react_to_fault_class()
        directly to force the BOOM reaction if confirmation fails or
        times out. EDEN herself does no asking or waiting -- she only
        agrees to stay quiet on an excused boom channel each cycle it
        stays excused. Scoped to BOOM specifically, per Jay's
        instruction -- a MAJOR/NON_URGENT channel's excusal is
        unaffected, same behaviour as before this change.

        Returns None ONLY when at least one non-NOMINAL channel was
        actually found and EVERY one of them was excused-and-skipped
        -- genuinely nothing to react to. A payload with no per-
        channel detail at all (no "readings", or none non-NOMINAL --
        agents/ghost_mode.py's own synthetic payloads, pre-dating
        GRACIE's any-sensor upgrade) still falls back to MAJOR, same
        as always -- SPEC.md's "unknown means major", unchanged by
        this round."""
        worst = None
        any_channel_considered = False
        for channel, info in payload.get("readings", {}).items():
            if info.get("severity") not in ("WARNING", "FAULT"):
                continue
            any_channel_considered = True
            sense = info.get("causing_sense")
            fc = self.fault_class_table.get(channel, {}).get(sense) if sense is not None else None
            if fc is None:
                fc = FaultClass.MAJOR
            if fc == FaultClass.BOOM and info.get("excused"):
                continue
            if worst is None or _FAULT_CLASS_RANK[fc] > _FAULT_CLASS_RANK[worst]:
                worst = fc
        if worst is not None:
            return worst
        return None if any_channel_considered else FaultClass.MAJOR

    def on_health_event(self, payload):
        health = payload.get("system_health")
        self.logger.info(f"Health event received: {health}")
        if health not in ("WARNING", "FAULT"):
            self.status = "MONITORING"
            self.send_status_update()
            return

        fault_class = self.classify_fault_class(payload)
        if fault_class is None:
            # Every non-NOMINAL channel this cycle was excused and
            # pending the owning agent's confirmation -- genuinely
            # nothing to react to yet, not "unknown -> MAJOR".
            self.logger.info("Every non-NOMINAL channel this cycle is excused, pending confirmation -- staying quiet")
            self.status = "MONITORING"
            self.send_status_update()
            return
        self.react_to_fault_class(fault_class)

    def confirm_settled(self, channel: str, value: float) -> bool:
        """Standard release, step 2 (Ccode update.txt "JAY -- DESIGN
        DECIDED": "GRACIE asks EDEN; EDEN checks the readings herself
        and confirms"). An independent re-check against EDEN's OWN
        copy of GRACIE's level bounds for this channel -- NOT the
        separate, bigger, deliberately-deferred-elsewhere system of
        EDEN holding her own TIGHTER tolerances (agents/eden.py's own
        earlier docstring names that as its own future round); this
        is a sanity echo-check against the SAME bounds GRACIE already
        uses. No bounds on file for this channel -- she genuinely
        can't verify, so she does not confirm, same cautious-default
        pattern as "unknown fault class means major" elsewhere in
        this file."""
        bounds = self.level_bounds_table.get(channel)
        if bounds is None:
            self.logger.info(f"{channel}: no level bounds on file -- cannot independently confirm, not confirmed")
            return False
        low, high = bounds
        confirmed = low <= value <= high
        self.logger.info(f"{channel}: confirm_settled value={value} bounds=[{low}, {high}] -> {confirmed}")
        return confirmed

    def react_to_fault_class(self, fault_class: FaultClass, reason: str = "GRACIE"):
        """The actual HOLD/SAFE_MODE/log-only reaction for one fault
        class -- extracted from on_health_event so a confirmation
        tracker (sim/expected_cause_confirmation.py) can force the
        BOOM reaction directly when an excused boom-channel reading
        fails to confirm or times out, without on_health_event's own
        health/classify_fault_class gate (which would otherwise stay quiet on an
        excused channel every cycle, correctly, until this is called).
        `reason` tags the command/log, same CommandPacket shape either
        way -- defaults to "GRACIE" for on_health_event's own calls,
        unchanged behaviour."""
        if fault_class == FaultClass.NON_URGENT:
            self.logger.info(f"Non-urgent fault -- flagged and logged, craft keeps running (reason={reason})")
            self.status = "MONITORING"
        elif fault_class == FaultClass.BOOM:
            self.logger.error(f"EDEN detected a BOOM fault! Sending SAFE_MODE command... (reason={reason})")
            self.status = "SAFE_MODE"
            cmd = CommandPacket(command="SAFE_MODE", mode=None, reason=f"{reason}_BOOM")
            self.bus.publish("cmd/propulsion", cmd.__dict__)
        else:  # MAJOR, including "unknown" -- SPEC.md: unknown means major
            self.logger.error(f"EDEN detected a MAJOR fault! Commanding HOLD... (reason={reason})")
            self.status = "HOLD"
            cmd = CommandPacket(command="NAV_ADJUST", mode="HOLD", reason=f"{reason}_MAJOR")
            self.bus.publish("cmd/nav", cmd.__dict__)
        # Publish on every event, not just a command-triggering one, so the
        # coordinator's EDEN entry stays as current as GRACIE/LUNAE's
        # instead of lagging behind until the next explicit command.
        self.send_status_update()
