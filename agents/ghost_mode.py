# agents/ghost_mode.py
# Added 2026-10-23 — Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""GhostModeHarness — SPEC.md "Wiring plan and ghost mode," GRACIE only.

Task 3 of HANDOVER.md's work queue: wire GRACIE's FAULT reports into
EscalationOrchestrator without changing what currently controls the
ship. "The old wiring" — EdenAgent — keeps full control. This harness
only watches the same real "telemetry/health" traffic EDEN already
reacts to, asks the orchestrator what it would have done, and logs the
comparison. It never publishes to the bus, never calls a command
method on any agent, and never changes GracieAgent, EdenAgent, or
EscalationOrchestrator.

Interpretive calls made this pass, agreed with Jay before building
(see "Ccode update.txt" history for task 3):

1. No independent second check on GRACIE's faults yet. SPEC.md's
   normal path (triage()) requires two rule sets — the agent's own and
   the orchestrator's own harder one — to independently agree before
   calling something VIOLATED. No real threshold data exists for
   either side of that check (SPEC.md's own open item), and GRACIE's
   own wiring already resolves "only faults go to the orchestrator" —
   by the time a report reaches this harness, GRACIE has already made
   the only call that matters. So triage() is skipped here: every
   GRACIE FAULT goes straight to decide() with Severity.VIOLATED. This
   is a known, named gap, not a quiet shortcut — the orchestrator is
   not yet doing real independent validation on GRACIE's faults, and
   won't be until real rule data exists.
   UPDATE, 2027-01-01 (BUILD QUEUE FROM THE SAFETY CASE, Job 7,
   ghost-excusal-awareness): that "straight to decide()" line is now
   only true once a genuinely unexcused channel exists in the report.
   Before this round, `_handle` read nothing but the aggregate
   `system_health` — it had no way to tell a FAULT entirely caused by
   an excused BOOM channel (EDEN's own, already-built pass — see
   agents/eden.py's `classify_fault_class`) apart from a real one, so
   it always assumed escalation was needed even on cycles where EDEN's
   real reaction correctly stays MONITORING. This harness now calls
   `eden.classify_fault_class(payload)` — the exact same real,
   already-tested excusal pass EDEN runs on herself for this same
   event, not a second, independently invented rule — before deciding
   whether there's anything left to escalate. `None` (every non-NOMINAL
   channel excused-BOOM) is logged as its own outcome and never reaches
   decide(); anything else goes straight to decide() with
   Severity.VIOLATED exactly as before. Found and fixed after
   sim/RESULTS.md's own 50-seed rerun surfaced 59 disagreements of
   exactly this shape (4 of 50 seeds, `with_expected_causes` only).

2. "The old wiring" means EdenAgent's reaction specifically — the one
   thing that currently *acts* on a GRACIE fault (commanding
   SAFE_MODE). This harness reads `eden.status` right after dispatching
   to the orchestrator, relying on main.py subscribing this harness to
   "telemetry/health" *after* eden.on_health_event, so EDEN has already
   updated its status for this exact event by the time this handler
   runs. See test_ghost_mode_depends_on_subscription_order_after_eden
   in ghost_mode_test.py — it exists specifically to catch it if that
   ordering ever changes.

3. GRACIE has no fault-class concept (major/non-urgent) at all today —
   only NOMINAL/WARNING/FAULT. Since GracieAgent isn't being changed,
   every GRACIE fault is "unknown class" by construction, which
   SPEC.md's own fallback already resolves (unknown means major). This
   harness doesn't classify anything itself; it only logs that the
   question doesn't yet apply to GRACIE.
   UPDATE, 2026-10-28 (Item C): GracieAgent herself now CAN carry a
   fault class per sense, and EdenAgent now reacts to it (HOLD for
   major, SAFE_MODE for boom, no action for non-urgent) -- but this
   harness still doesn't read `payload["readings"]` at all (point 4
   below), so point 3's "unknown class" observation still holds for
   every comparison THIS harness itself logs, as a property of what
   it chooses to look at, not a claim that GRACIE/EDEN lack the
   concept any more. Not expanded to classify anything itself this
   round -- still scope point 5's "no rerun ladder, no sign-off,
   nothing to attach to yet" reasoning, now extended to classification
   too.

4. No raw readings in this harness's own log. At the time this was
   built, GracieAgent.report_health() only ever published
   {"system_health", "source", "timestamp"} to "telemetry/health", so
   there was nothing to log beyond health-state. GRACIE's later
   any-sensor upgrade (agents/gracie.py) added a "readings" key with
   her actual per-channel values -- this harness still doesn't read
   or log it, by original design choice now, not for lack of data.
   Nothing here needed to change for that upgrade: see
   test_real_upgraded_gracie_payload_still_triggers_ghost_mode in
   ghost_mode_test.py.

5. Scope is deliberately narrow: one FAULT in, one orchestrator verdict
   out (decide()'s result), logged against EDEN's real action. No
   rerun ladder, no EDEN-silence degradation, no sign-off — none of
   that machinery has anything to attach to yet (GRACIE has no rerun
   trigger, and no sign-off confirmations exist anywhere in the mesh).

Safety requirement (Jay, task 3 approval): ghost mode must never be
able to affect the real system. Every exception, bad payload, or
logging failure inside this harness is caught and logged here, never
allowed to propagate — not relying solely on EventBus's own per-handler
isolation (core/bus.py), since that isolation is a property of a
different file and this harness's own safety should not be implicit.
"""

from core.bus import EventBus
from core.logger import setup_agent_logger
from agents.escalation_orchestrator import AgentReport, EscalationOrchestrator, Severity


class GhostModeHarness:
    """Watches GRACIE's real "telemetry/health" traffic and logs what
    EscalationOrchestrator would have decided, alongside what EDEN
    actually did, without controlling anything."""

    def __init__(self, bus: EventBus, eden, orchestrator: EscalationOrchestrator):
        self.logger = setup_agent_logger("ghost_mode")
        self.bus = bus
        self.eden = eden
        self.orchestrator = orchestrator
        self._comparison_log = []
        self.bus.subscribe("telemetry/health", self.on_health_event)

    def comparison_log(self):
        """Every FAULT comparison made so far, same read-only-copy
        convention as EscalationOrchestrator.decision_log()."""
        return list(self._comparison_log)

    def ghost_check_release(self, channel, value, real_released, second_offset=None):
        """Fault-clearing job addendum (Ccode update.txt, "JAY --
        ADDITION... the ORCHESTRATOR in the sim"): "The orchestrator's
        ghost gives its own would-be sign-off answer for every
        release, logged in the ghost log and compared with what
        actually happened." The orchestrator does NOT sign off for
        real in the sim (its own confirm() slot in sim/human_signoff.
        py is unconditionally True, same "no independent check exists
        yet" precedent as everywhere else in this mesh) -- this is
        that independent check, finally given somewhere to run: the
        SAME confirm_settled() value-vs-bounds check EDEN already uses
        for standard release, applied here to a BOOM release instead.
        Meaningful, not vacuous -- the real boom release is driven
        entirely by ground truth (is the planted fault still live),
        never by the current VALUE, so this can genuinely disagree
        (e.g. a kick still decaying the instant the fault's own window
        closes). Counted into the SAME comparison log/agree field
        run_scored() already reads for ghost_mode_disagreements --
        not a new, separate metric.

        Added 2027-01-01 (BUILD QUEUE ROUND 2, R2B): R2's own finding
        was that this log only ever let callers count disagreements
        (`len(ghost_disagreements)`), never re-examine one -- the
        actual comparison (reading, bound, which way each side called
        it) was computed, then thrown away, every time. `second_offset`
        (the caller already has it, same as every other tick-driven
        caller in this mesh) and the channel's own level bounds are
        now carried on every entry, not just RELEASE_CHECK's two
        existing outcome fields, so a future disagreement can be
        re-examined directly from the saved record instead of needing
        a rerun."""
        bound = self.eden.level_bounds_table.get(channel)
        ghost_would_release = self.eden.confirm_settled(channel, value)
        agree = ghost_would_release == real_released
        self._comparison_log.append({
            "timestamp": second_offset,
            "source": channel,
            "health": "RELEASE_CHECK",
            "ghost_outcome": "RELEASE" if ghost_would_release else "WITHHOLD",
            "ghost_reason": "boom_release_ghost_check",
            "old_wiring_status": "RELEASE" if real_released else "WITHHOLD",
            "agree": agree,
            "value": value,
            "bound": list(bound) if bound is not None else None,
        })
        if not agree:
            self.logger.warning(
                "GHOST SIGNOFF DISAGREEMENT "
                f"channel={channel} value={value} ghost_would_release={ghost_would_release} "
                f"real_released={real_released}"
            )
        return agree

    def ghost_check_fix(self, channel, value, fault_still_live, real_approved):
        """Fix-and-recover job addendum (Ccode update.txt, "BUILD THE
        BACKUP BATTERY SWITCH": "Orchestrator: ghost only, logging its
        would-be view of the fix and the release"). The REAL mutual
        sign-off (sim/fix_and_recover.py) approves a fix on a VALUE-
        based check -- `not eden.confirm_settled(channel, value)`, is
        this reading genuinely still outside her own bounds. Checking
        the ghost the SAME way would be tautological (same inputs, same
        answer, every time) -- so, same "real and ghost check two
        genuinely different things" split as ghost_check_release()
        above, just the other way round: THAT method's real decision is
        ground-truth-driven and its ghost check is value-based; THIS
        one's real decision is value-based, so its ghost check is
        ground-truth-driven instead -- `fault_still_live`, the SAME
        kind of ground-truth liveness check sim/standard_release.py and
        sim/human_signoff.py already use, supplied by the caller (this
        harness has no faults list of its own to check against, same
        "caller supplies it" boundary as everywhere else in this file).

        HONEST CAVEAT, same as sim/expected_cause_confirmation.py's own
        ghost-equivalent check: in this round's real run, the real
        mutual sign-off only ever fires while the fault is still
        genuinely live by both measures at once (a value-based fault
        and a ground-truth-live one), so this always agrees in
        practice. Genuine disagreement is proven by unit test instead,
        on a fabricated case the real run doesn't produce."""
        agree = fault_still_live == real_approved
        self._comparison_log.append({
            "timestamp": None,
            "source": channel,
            "health": "FIX_CHECK",
            "ghost_outcome": "APPROVE" if fault_still_live else "REFUSE",
            "ghost_reason": "fix_signoff_ghost_check",
            "old_wiring_status": "APPROVE" if real_approved else "REFUSE",
            "agree": agree,
        })
        if not agree:
            self.logger.warning(
                "GHOST FIX-SIGNOFF DISAGREEMENT "
                f"channel={channel} value={value} fault_still_live={fault_still_live} "
                f"real_approved={real_approved}"
            )
        return agree

    def on_health_event(self, payload):
        try:
            self._handle(payload)
        except Exception:
            # Ghost mode must never take the real system down with it.
            self.logger.exception(
                f"ghost mode harness error, swallowed, no effect on real system: payload={payload}"
            )

    def _handle(self, payload):
        health = payload.get("system_health")
        if health != "FAULT":
            # "GRACIE fixes and logs her own warnings. Only faults go
            # to the orchestrator." NOMINAL/WARNING stay local to
            # GRACIE, exactly as today — ghost mode has nothing to do.
            return

        source = payload.get("source", "UNKNOWN")
        report = AgentReport(agent=source, value=payload, timestamp=payload.get("timestamp"))

        old_wiring_status = self.eden.status
        # Item C (2026-10-28): EDEN can now react with HOLD (major) as
        # well as SAFE_MODE (boom) -- both are her actually taking
        # protective action on a fault, as opposed to MONITORING
        # (non-urgent, flagged and logged, nothing done). Checking
        # only "SAFE_MODE" here would now read a real HOLD reaction as
        # "EDEN did nothing," a false disagreement -- caught by
        # re-reading this file's own reasoning once EDEN could react
        # two different ways, not by a failing test (the synthetic
        # payloads this file's own tests use carry no "readings", so
        # they fall back to MAJOR -> HOLD and would have shown this
        # immediately regardless).
        old_wiring_acted = old_wiring_status in ("HOLD", "SAFE_MODE")

        # Job 7 (see module docstring, point 1's 2027-01-01 update):
        # the SAME real excusal pass EDEN just ran on this exact event
        # (per point 2's subscription-order guarantee, she already has
        # — old_wiring_status above already reflects it). None means
        # every non-NOMINAL channel this cycle is an excused BOOM
        # channel -- genuinely nothing left to escalate, so the ghost's
        # own verdict is "no action" without ever asking the
        # orchestrator, same as EDEN herself never asking hers.
        fault_class = self.eden.classify_fault_class(payload)
        if fault_class is None:
            ghost_would_escalate = False
            ghost_outcome = "EXCUSED_NO_ACTION"
            ghost_reason = "every_nonnominal_channel_excused"
        else:
            # Known gap (see module docstring, point 1): no independent
            # second check on GRACIE's faults yet. Treated as already-
            # decided, straight to decide().
            ghost_result = self.orchestrator.decide(report, Severity.VIOLATED)
            ghost_would_escalate = ghost_result.outcome == "EDEN"
            ghost_outcome = ghost_result.outcome
            ghost_reason = ghost_result.reason

        agree = old_wiring_acted == ghost_would_escalate

        self._comparison_log.append({
            "timestamp": payload.get("timestamp"),
            "source": source,
            "health": health,
            "ghost_outcome": ghost_outcome,
            "ghost_reason": ghost_reason,
            "old_wiring_status": old_wiring_status,
            "agree": agree,
        })

        self.logger.info(
            "GHOST COMPARISON "
            f"source={source} health={health} "
            f"ghost_outcome={ghost_outcome} ghost_reason={ghost_reason} "
            f"old_wiring_status={old_wiring_status} "
            f"agree={agree}"
        )
        if not agree:
            self.logger.warning(
                "GHOST DISAGREEMENT "
                f"source={source} ghost_outcome={ghost_result.outcome} "
                f"old_wiring_status={old_wiring_status}"
            )
