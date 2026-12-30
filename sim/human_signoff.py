# sim/human_signoff.py
# Added 2026-10-27 -- Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Simulated human sign-off for the simulated LEON craft (Item 3b,
Jay's approved change 6). SPEC.md's Sign-off rules need a human in the
loop before a fault-hold releases; this sim has none, so without
something standing in for one, every latch (real or falsely
triggered) persists for the rest of this one continuous 6-hour run --
exactly why the first round found EDEN in SAFE_MODE for 20,766/21,600
samples (96%) of it, regardless of what the plan did for any
individual channel.

SIM-ONLY STAND-IN, lives here, not in agents/ -- never touches
GracieAgent's own logic beyond calling her existing clear_fault
(channel), the same method a real human-confirmed release already
uses, and drives EscalationOrchestrator's real sign-off state machine
(start_signoff/confirm) rather than bypassing it -- "exercise the full
chain" (the original approved plan's point 7) already named sign-off
as in scope; the first round never actually exercised it (only
decide(), via ghost_mode.py/escalation_watch.py).

MECHANICS: tracks, per channel, how long its OWN FAULT latch has been
continuously active. The other three sign-off parties (ORCHESTRATOR,
ORIGINATING_AGENT, EDEN) have no independent check of their own yet --
same documented, named gap as agents/ghost_mode.py's own module
docstring, point 1 -- so they simply confirm whatever GRACIE already
reported; only HUMAN is genuinely delayed. Once a channel's latch has
been active for at least RESPONSE_DELAY_SECONDS (a sim-only
parameter, not a real spacecraft number -- reused from this sim's own
CHESTER_REFRESH_PERIOD_SECONDS scale for consistency, not invented
fresh), "the human" checks sim/fault_injection.py's own known truth
for that exact second: is this channel currently inside one of the
planted faults' own window? If yes, the human correctly recognises
it's still live and does NOT confirm release (one sign-off retest
follows automatically, per EscalationOrchestrator's own major-fault
rule, then HOLD -- harmless; the next tick where the fault genuinely
isn't live any more simply overwrites every party's confirmation and
releases, no special-case handling needed). If no (a false alarm, or
a real fault whose window has already closed), the human confirms,
all four agree, and clear_fault(channel) actually fires.

Jay's NOTE for a later round, not built here: a variant where the
simulated human sometimes answers wrong, to test whether the four-way
sign-off itself catches human error ("humans can miss things").

Added 2026-12-30 (BUILD QUEUE FROM THE SAFETY CASE, Job 1 -- C8):
SPEC.md's Sign-off rules, last row -- "any party needed for a
sign-off is unavailable -> safe mode." HUMAN is the only party this
tracker genuinely waits on (ORCHESTRATOR/ORIGINATING_AGENT/EDEN
confirm immediately above, same documented gap as the rest of this
file), so it's the only one checked here: each tick, before (and
regardless of) the response-delay gate below, `elapsed` since the
latch and whether a real answer has actually been produced yet
(`elapsed >= response_delay_seconds` -- the ground-truth check right
below always answers the SAME tick it's finally asked, so "has
answered" and "has passed response_delay_seconds" are the same fact
here) go to EscalationOrchestrator.check_signoff_availability(). With
a sane heartbeat window (longer than response_delay_seconds, as
run_sim_test.py's SIGNOFF_HEARTBEAT_WINDOW_SECONDS sets it), this
never fires -- the human always eventually answers in this sim, by
construction, same honest "built but not reached by current
scenarios" caveat as OVERRIDE_AVAILABLE/HOLD_COURSE already carry.
Directly exercised instead by sim/human_signoff_test.py, including a
deliberately-too-short window to prove the link is real, not just
theoretical.

On SAFE_MODE: calls eden.react_to_fault_class(FaultClass.BOOM, ...) --
the SAME public method sim/expected_cause_confirmation.py already
uses to force a BOOM reaction -- rather than writing eden.status
directly, same "call what's already exposed" discipline as everywhere
else in this file."""

from agents.escalation_orchestrator import AgentReport, EscalationOrchestrator, FaultClass, SignOffParty


class HumanSignoff:
    def __init__(self, gracie, eden, orchestrator: EscalationOrchestrator, faults, response_delay_seconds):
        self.gracie = gracie
        self.eden = eden
        self.orchestrator = orchestrator
        self.faults = faults
        self.response_delay_seconds = response_delay_seconds
        self._fault_since = {}       # channel -> second_offset the latch started
        self._signoff_states = {}    # channel -> SignOffState, once sign-off has begun
        self.released_this_tick = []  # (channel, value) pairs released by the most recent tick() call
        self.safe_mode_triggered_this_tick = []  # (channel, value) pairs safe-moded by the most recent tick() call

    def _is_boom(self, channel):
        """Fault-clearing job (9 November 2026): narrowed to BOOM
        faults only -- SPEC.md's "Standard release" path (sim/
        standard_release.py, added the same round) now handles
        MAJOR/NON_URGENT. A channel with no causing_sense yet, or no
        table entry, is NOT boom (same "nothing to react to yet"
        reasoning as agents/eden.py's own None-vs-MAJOR distinction --
        this tracker simply has nothing to do for it, StandardRelease
        does)."""
        last = self.gracie._last_readings.get(channel)
        if last is None or last["severity"] != "FAULT":
            return False
        sense = last.get("causing_sense")
        if sense is None:
            return False
        return self.eden.fault_class_table.get(channel, {}).get(sense) == FaultClass.BOOM

    def _channel_is_within_an_active_fault(self, channel, second_offset):
        for f in self.faults:
            if channel in f["channel"].split(",") and f["start_s"] <= second_offset < f["end_s"]:
                return True
        return False

    def tick(self, second_offset):
        """Call once per cycle, after GRACIE has processed this
        cycle's readings. Releases any BOOM-classed channel whose
        FAULT latch has run past the response delay and is not
        currently inside a real, still-live planted fault.
        MAJOR/NON_URGENT faults are sim/standard_release.py's job,
        not this tracker's -- narrowed here, 9 November 2026.

        self.released_this_tick: channels released by THIS call,
        reset every call -- orchestrator ghosting (agents/ghost_mode.
        py's ghost_check_release(), added the same round) reads this
        to know which boom releases just happened, to independently
        re-check against."""
        self.released_this_tick = []
        self.safe_mode_triggered_this_tick = []
        for channel, last in list(self.gracie._last_readings.items()):
            if not self._is_boom(channel):
                self._fault_since.pop(channel, None)
                self._signoff_states.pop(channel, None)
                continue

            if channel not in self._fault_since:
                self._fault_since[channel] = second_offset

            if channel not in self._signoff_states:
                report = AgentReport(agent="GRACIE", value={"channel": channel}, timestamp=second_offset)
                self._signoff_states[channel] = self.orchestrator.start_signoff(report, FaultClass.BOOM)

            state = self._signoff_states[channel]
            elapsed = second_offset - self._fault_since[channel]

            # C8: has the human actually answered yet? The ground-truth
            # check further down always answers the same tick it's
            # finally asked, so "answered" and "past response_delay_
            # seconds" are the same fact here.
            unavailable = self.orchestrator.check_signoff_availability(
                state, SignOffParty.HUMAN,
                elapsed_since_ping_seconds=elapsed,
                responded=elapsed >= self.response_delay_seconds,
            )
            if unavailable is not None:
                self.eden.react_to_fault_class(FaultClass.BOOM, reason="SIGNOFF_PARTY_UNAVAILABLE")
                self.safe_mode_triggered_this_tick.append((channel, last["value"]))
                self._fault_since.pop(channel, None)
                self._signoff_states.pop(channel, None)
                continue

            if elapsed < self.response_delay_seconds:
                continue
            # Re-confirmed every tick past the delay, not just once --
            # a prior retest may have cleared these, and re-sending an
            # unchanged "True" is harmless either way (confirm() just
            # overwrites, "order doesn't matter").
            self.orchestrator.confirm(state, SignOffParty.ORCHESTRATOR, True)
            self.orchestrator.confirm(state, SignOffParty.ORIGINATING_AGENT, True)
            self.orchestrator.confirm(state, SignOffParty.EDEN, True)

            still_live = self._channel_is_within_an_active_fault(channel, second_offset)
            result = self.orchestrator.confirm(state, SignOffParty.HUMAN, not still_live)
            if result is not None and result.outcome == "RELEASE":
                self.released_this_tick.append((channel, last["value"]))
                self.gracie.clear_fault(channel)
                self._fault_since.pop(channel, None)
                self._signoff_states.pop(channel, None)
