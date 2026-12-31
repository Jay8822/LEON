# agents/escalation_orchestrator_test.py
# Added 2026-08-01 — Jay Pratt + AI (Claude, Anthropic).
"""Checks for EscalationOrchestrator, one per step of SPEC.md's
"Escalation chain (in order)", plus the bypass rule and the logging
requirement.

Everything here is synthetic: fake RuleSets and hand-built AgentReport
objects, not real GracieAgent/EthanAgent/etc. output. That's deliberate
(see agents/escalation_orchestrator.py's module docstring) — this
component is self-contained in this pass, and these are example/
fixture values, not claims about real spacecraft thresholds.

Steps 1 (self-check) and 2 (load varies by mission phase) have no test
here because SPEC.md assigns both to agent-owned behaviour / mission
context, not orchestrator logic — there is nothing on this class to
exercise for them. See the escalation_orchestrator.py module docstring.

Also covers SPEC.md's "Graceful degradation when EDEN does not
respond" (send_to_eden() / check_eden_silence()), added 2026-10-21, and
the "Four-way sign-off" retest ladder / "After a manual override"
(start_signoff(), confirm(), use_override(), override_unused(),
check_after_override(), light_flag_tick()), added the same day.

Also covers SPEC.md's Sign-off rules, last row -- "any party needed
for a sign-off is unavailable -> Safe mode" (check_signoff_
availability()), added 2026-12-30 (BUILD QUEUE FROM THE SAFETY CASE,
Job 1 -- C8).

Added 2026-12-30 (build-queue Job 3, safety-case C6): the bypass rule's
fault-class gate and literal BYPASS FLAG -- only MAJOR/BOOM may bypass,
unknown counts as MAJOR, NON-URGENT is refused and sent down the
normal route.

Run from the repo root:

    python -m agents.escalation_orchestrator_test
"""

from agents.escalation_orchestrator import (
    AgentReport,
    BypassReason,
    Consensus,
    EscalationOrchestrator,
    FaultClass,
    Severity,
    SignOffParty,
)

# Placeholder window/cycle lengths for the tests below. These are
# arbitrary test fixtures, not hardware-derived numbers -- SPEC.md marks
# all of them "to be set from hardware data. No default value[s]."
TEST_MAJOR_WINDOW_SECONDS = 5.0
TEST_NON_URGENT_WINDOW_SECONDS = 30.0
TEST_LIGHT_FLAG_CYCLE_MINUTES = 15.0
# Deliberately different per party -- SPEC.md's "its own heartbeat
# window" is taken literally; a single shared number would hide a bug
# where one party's window leaked into another's check.
TEST_SIGNOFF_HEARTBEAT_WINDOW_SECONDS = {
    SignOffParty.HUMAN: 40.0,
    SignOffParty.ORCHESTRATOR: 10.0,
    SignOffParty.ORIGINATING_AGENT: 15.0,
    SignOffParty.EDEN: 20.0,
}


class AlwaysViolated:
    """Fixture rule: everything is a violation. Not a real threshold."""
    def check(self, report):
        return Severity.VIOLATED


class AlwaysNominal:
    """Fixture rule: everything is fine. Not a real threshold."""
    def check(self, report):
        return Severity.NOMINAL


class ThresholdRule:
    """Fixture rule shaped like a real one would be: flags when
    report.value exceeds `limit`. `limit` here is an arbitrary example
    for the test, not a real spacecraft parameter."""
    def __init__(self, limit):
        self.limit = limit

    def check(self, report):
        return Severity.VIOLATED if report.value > self.limit else Severity.NOMINAL


def make_orchestrator(agent_rule, own_rule, **kwargs):
    kwargs.setdefault("major_fault_window_seconds", TEST_MAJOR_WINDOW_SECONDS)
    kwargs.setdefault("non_urgent_fault_window_seconds", TEST_NON_URGENT_WINDOW_SECONDS)
    kwargs.setdefault("light_flag_cycle_minutes", TEST_LIGHT_FLAG_CYCLE_MINUTES)
    kwargs.setdefault("signoff_heartbeat_window_seconds", TEST_SIGNOFF_HEARTBEAT_WINDOW_SECONDS)
    return EscalationOrchestrator(
        eden_rules={"GRACIE": agent_rule},
        own_rules={"GRACIE": own_rule},
        **kwargs,
    )


def report(agent="GRACIE", value=0, bypass=None, fault_class=None):
    return AgentReport(agent=agent, value=value, bypass=bypass, fault_class=fault_class)


# --- step 3: unresolved items go to the orchestrator first -----------------

def test_step3_intake_routes_through_triage_and_decide():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    result = orch.intake(report())
    assert result.outcome == "CLEAR", result
    assert result.reason == "nominal", result

    orch = make_orchestrator(AlwaysViolated(), AlwaysViolated())
    result = orch.intake(report())
    assert result.outcome == "EDEN", result
    assert result.reason == "violated_outright", result
    print("  ok: step 3 — intake() routes a normal report through triage+decide")


# --- step 4: orchestrator checks (violated outright vs conflicting) --------

def test_step4_triage_classification():
    both_violated = make_orchestrator(AlwaysViolated(), AlwaysViolated())
    assert both_violated.triage(report()) == Severity.VIOLATED

    both_nominal = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    assert both_nominal.triage(report()) == Severity.NOMINAL

    disagreeing = make_orchestrator(AlwaysViolated(), AlwaysNominal())
    assert disagreeing.triage(report()) == Severity.AMBIGUOUS

    disagreeing2 = make_orchestrator(AlwaysNominal(), AlwaysViolated())
    assert disagreeing2.triage(report()) == Severity.AMBIGUOUS

    # Realistic-shaped example: value 15 against two different example limits.
    threshold_mixed = make_orchestrator(ThresholdRule(limit=10), ThresholdRule(limit=20))
    assert threshold_mixed.triage(report(value=15)) == Severity.AMBIGUOUS
    print("  ok: step 4 — triage() requires both rule sets to agree for VIOLATED/NOMINAL")


# --- step 5: orchestrator decides (EDEN vs rerun) ---------------------------

def test_step5_decide_outcomes():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())

    violated = orch.decide(report(), Severity.VIOLATED)
    assert violated.outcome == "EDEN" and violated.reason == "violated_outright"

    nominal = orch.decide(report(), Severity.NOMINAL)
    assert nominal.outcome == "CLEAR" and nominal.reason == "nominal"

    ambiguous = orch.decide(report(), Severity.AMBIGUOUS)
    assert ambiguous.outcome == "RERUN_REQUESTED" and ambiguous.reason == "ambiguous"
    print("  ok: step 5 — decide() sends VIOLATED to EDEN, AMBIGUOUS to rerun, NOMINAL clears")


# --- step 6: rerun ladder ----------------------------------------------------

def test_step6_rerun_stable_result_escalates():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    r = report()
    orch.decide(r, Severity.AMBIGUOUS)  # seeds history with the original check
    result = orch.record_rerun(r, Severity.AMBIGUOUS)  # same result twice
    assert result.outcome == "EDEN" and result.reason == "rerun_stable", result
    print("  ok: step 6a — same result twice (rerun matches the original) -> EDEN")


def test_step6_rerun_differs_then_stabilizes():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    r = report()
    orch.decide(r, Severity.AMBIGUOUS)
    first = orch.record_rerun(r, Severity.VIOLATED)  # differs from original
    assert first.outcome == "RERUN_REQUESTED" and first.reason == "rerun_differs", first
    second = orch.record_rerun(r, Severity.VIOLATED)  # matches the previous rerun
    assert second.outcome == "EDEN" and second.reason == "rerun_stable", second
    print("  ok: step 6b — differs once, then stabilizes -> rerun again, then EDEN")


def test_step6_rerun_keeps_differing_escalates_regardless():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal(), max_reruns=3)
    r = report()
    orch.decide(r, Severity.AMBIGUOUS)  # check #1: AMBIGUOUS
    first = orch.record_rerun(r, Severity.VIOLATED)  # check #2: differs
    assert first.outcome == "RERUN_REQUESTED", first
    second = orch.record_rerun(r, Severity.NOMINAL)  # check #3: differs again
    assert second.outcome == "EDEN" and second.reason == "rerun_unstable", second
    print("  ok: step 6c — keeps differing past max_reruns -> EDEN regardless of parameters")


# --- step 7 / 8: consensus (clear path / unclear path) ----------------------

def test_step7_all_clear_releases():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    entries = [
        (report(agent="LUNAE"), Consensus.CLEAR),
        (report(agent="ETHAN"), Consensus.CLEAR),
    ]
    result = orch.consensus(entries)
    assert result.outcome == "CLEAR" and result.reason == "consensus_clear", result
    releases = [e for e in orch.decision_log() if e["kind"] == "release"]
    assert {e["agent"] for e in releases} == {"LUNAE", "ETHAN"}, releases
    print("  ok: step 7 — every involved agent all-clear -> release, logged for each")


def test_step8_any_dissent_goes_to_human():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    entries = [
        (report(agent="LUNAE"), Consensus.CLEAR),
        (report(agent="ETHAN"), Consensus.UNCLEAR),
    ]
    result = orch.consensus(entries)
    assert result.outcome == "HUMAN" and result.reason == "dissent:ETHAN", result
    print("  ok: step 8 — one dissenting agent is enough to escalate to a human")


# --- step 9: timeout / process-count floor -----------------------------------

def test_step9_process_count_floor():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal(), process_count_floor=5)
    assert orch.check_floor(report(), process_count=3, elapsed_seconds=1.0) is None
    result = orch.check_floor(report(), process_count=6, elapsed_seconds=1.0)
    assert result.outcome == "HUMAN" and result.reason == "timeout_floor", result
    print("  ok: step 9a — process-count floor escalates to human once crossed")


def test_step9_timeout_floor():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal(), timeout_seconds=60.0)
    assert orch.check_floor(report(), process_count=1, elapsed_seconds=10.0) is None
    result = orch.check_floor(report(), process_count=1, elapsed_seconds=61.0)
    assert result.outcome == "HUMAN" and result.reason == "timeout_floor", result
    print("  ok: step 9b — time floor escalates to human once crossed, independent of process count")


# --- bypass rule --------------------------------------------------------------

def test_bypass_ethan_need_human_now():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    r = report(agent="ETHAN", bypass=BypassReason.ETHAN_NEED_HUMAN_NOW, fault_class=FaultClass.MAJOR)
    result = orch.intake(r)
    assert result.outcome == "HUMAN" and result.reason == "bypass:ETHAN_NEED_HUMAN_NOW", result
    assert result.bypass_flag is True, result
    bypasses = [e for e in orch.decision_log() if e["kind"] == "bypass"]
    assert len(bypasses) == 1 and bypasses[0]["agent"] == "ETHAN", bypasses
    print("  ok: bypass — ETHAN's need-a-human-now skips the gate, flagged, noted, logged")


def test_bypass_critical_malfunction():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    r = report(agent="GRACIE", bypass=BypassReason.CRITICAL_MALFUNCTION, fault_class=FaultClass.BOOM)
    result = orch.intake(r)
    assert result.outcome == "HUMAN" and result.reason == "bypass:CRITICAL_MALFUNCTION", result
    assert result.bypass_flag is True, result
    bypasses = [e for e in orch.decision_log() if e["kind"] == "bypass"]
    assert len(bypasses) == 1 and bypasses[0]["agent"] == "GRACIE", bypasses
    print("  ok: bypass — a critical malfunction from any agent skips the gate too, flagged")


def test_bypass_unknown_fault_class_counts_as_major():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    r = report(agent="ETHAN", bypass=BypassReason.ETHAN_NEED_HUMAN_NOW)  # fault_class left unset
    result = orch.intake(r)
    assert result.outcome == "HUMAN" and result.bypass_flag is True, result
    unknowns = [
        e for e in orch.decision_log()
        if e["kind"] == "decision" and "unknown fault" in e["detail"]
    ]
    assert len(unknowns) == 1, orch.decision_log()
    print("  ok: bypass — unknown fault class counts as MAJOR (C1), still allowed to bypass")


def test_bypass_refused_for_non_urgent_fault():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    r = report(
        agent="GRACIE", bypass=BypassReason.CRITICAL_MALFUNCTION, fault_class=FaultClass.NON_URGENT
    )
    result = orch.intake(r)
    # Refused -> falls through to the normal route: AlwaysNominal on
    # both sides -> triage() NOMINAL -> decide() CLEAR, same as any
    # ordinary non-bypass nominal report.
    assert result.outcome == "CLEAR" and result.reason == "nominal", result
    assert result.bypass_flag is False, result
    refusals = [e for e in orch.decision_log() if e["kind"] == "bypass_refused"]
    assert len(refusals) == 1 and refusals[0]["agent"] == "GRACIE", refusals
    bypasses = [e for e in orch.decision_log() if e["kind"] == "bypass"]
    assert len(bypasses) == 0, bypasses
    print("  ok: bypass — a NON-URGENT fault is refused the bypass and goes the normal route")


# --- graceful degradation when EDEN does not respond -------------------------

def test_eden_silence_window_not_yet_elapsed():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    pending = orch.send_to_eden(report(), fault_class=FaultClass.MAJOR)
    assert orch.check_eden_silence(pending, elapsed_seconds=1.0) is None
    print("  ok: EDEN-silence — no outcome before the window elapses")


def test_eden_silence_major_fault_holds_and_is_passed():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    pending = orch.send_to_eden(report(), fault_class=FaultClass.MAJOR)
    result = orch.check_eden_silence(pending, elapsed_seconds=TEST_MAJOR_WINDOW_SECONDS + 1)
    assert result.outcome == "HOLD" and result.reason == "major_unresponsive_passed", result
    print("  ok: EDEN-silence — major fault unresponsive -> HOLD, passed to a human")


def test_eden_silence_non_urgent_fault_still_live_is_flagged():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    pending = orch.send_to_eden(report(), fault_class=FaultClass.NON_URGENT)
    result = orch.check_eden_silence(
        pending, elapsed_seconds=TEST_NON_URGENT_WINDOW_SECONDS + 1, fault_still_live=True
    )
    assert result.outcome == "FLAGGED" and result.reason == "non_urgent_unresponsive_flagged", result
    print("  ok: EDEN-silence — non-urgent fault still live -> FLAGGED, craft keeps running")


def test_eden_silence_non_urgent_resolved_on_own_is_still_logged():
    """SPEC.md's core principle: 'Everything is logged, regardless.' A
    non-urgent fault that cleared on its own gets no flag and no hold,
    but must still show up in the decision log."""
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    pending = orch.send_to_eden(report(), fault_class=FaultClass.NON_URGENT)
    result = orch.check_eden_silence(
        pending, elapsed_seconds=TEST_NON_URGENT_WINDOW_SECONDS + 1, fault_still_live=False
    )
    assert result.outcome == "CLEARED_NO_ACTION", result
    assert result.reason == "non_urgent_resolved_on_own", result
    log = orch.decision_log()
    matching = [e for e in log if "cleared on its own" in e["detail"]]
    assert matching, f"expected a log entry recording the self-resolved fault, got: {log}"
    print("  ok: EDEN-silence — non-urgent fault resolved on its own: no flag, no hold, but logged")


def test_eden_silence_unknown_fault_class_treated_as_major():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    pending = orch.send_to_eden(report(), fault_class=None)
    assert pending.fault_class == FaultClass.MAJOR
    result = orch.check_eden_silence(pending, elapsed_seconds=TEST_MAJOR_WINDOW_SECONDS + 1)
    assert result.outcome == "HOLD" and result.reason == "major_unresponsive_passed", result
    log = orch.decision_log()
    assert any("unknown -> treated as MAJOR" in e["detail"] for e in log), log
    print("  ok: EDEN-silence — unknown fault class is treated as major, and that's logged")


def test_eden_silence_non_urgent_unknown_liveness_treated_as_still_live():
    """Module docstring's own documented cautious default: when the
    caller doesn't know whether a non-urgent fault is still live
    (fault_still_live left at its None default), it's treated as still
    live -- same erring-toward-flagging pattern as the unknown-fault-
    class rule. No test exercised this default before now."""
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    pending = orch.send_to_eden(report(), fault_class=FaultClass.NON_URGENT)
    result = orch.check_eden_silence(pending, elapsed_seconds=TEST_NON_URGENT_WINDOW_SECONDS + 1)
    assert result.outcome == "FLAGGED" and result.reason == "non_urgent_unresponsive_flagged", result
    print("  ok: EDEN-silence — non-urgent fault with unknown liveness is treated as still live -> FLAGGED")


def test_eden_silence_non_urgent_fault_never_holds_or_safe_modes():
    """Safety case C9, stated plainly: EDEN-silent non-urgent faults
    never on their own produce a HOLD or a SAFE_MODE, whatever the
    liveness answer. Swept here explicitly rather than left implicit in
    the outcome-specific tests above. On its own this only proves the
    string "SAFE_MODE" never comes back from check_eden_silence() --
    see test_eden_silence_non_urgent_fault_never_safe_modes_even_when_
    real_safe_mode_is_live below for the version that exercises the
    real mechanism (now merged from JOB 1 / signoff-unavailable-safe-
    mode) rather than just its absence."""
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    for still_live in (True, False, None):
        pending = orch.send_to_eden(report(), fault_class=FaultClass.NON_URGENT)
        result = orch.check_eden_silence(
            pending, elapsed_seconds=TEST_NON_URGENT_WINDOW_SECONDS + 1, fault_still_live=still_live
        )
        assert result.outcome not in ("HOLD", "SAFE_MODE"), (still_live, result)
    print("  ok: EDEN-silence — a non-urgent fault never HOLDs or SAFE_MODEs on its own, any liveness answer")


def test_eden_silence_non_urgent_fault_never_safe_modes_even_when_real_safe_mode_is_live():
    """Closes the gap left by JOB 5 (BUILD QUEUE FROM THE SAFETY CASE):
    that job's sweep above could only prove the SAFE_MODE string never
    came back from check_eden_silence(), because SAFE_MODE wasn't a
    reachable outcome anywhere in this module yet -- JOB 1's mechanism
    (missing sign-off -> SAFE_MODE, check_signoff_availability()) was
    still on its own unmerged branch. Now that it's merged, re-check C9
    against the REAL thing: for the very same fault, drive its
    SignOffState into genuine, triggered safe_mode (a party missing its
    own heartbeat window) first, THEN run check_eden_silence() across
    every liveness answer. check_eden_silence() takes a PendingEdenKnock,
    never a SignOffState, so it has no way to read state.safe_mode at
    all -- this proves that structural separation holds in practice,
    not just that the two methods happen not to share a variable name."""
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    shared_report = report(fault_class=FaultClass.NON_URGENT)

    state = orch.start_signoff(shared_report, FaultClass.NON_URGENT)
    window = TEST_SIGNOFF_HEARTBEAT_WINDOW_SECONDS[SignOffParty.HUMAN]
    availability = orch.check_signoff_availability(
        state, SignOffParty.HUMAN, elapsed_since_ping_seconds=window + 1, responded=False
    )
    assert availability.outcome == "SAFE_MODE", availability
    assert state.safe_mode is True, state  # the real mechanism, actually tripped

    pending = orch.send_to_eden(shared_report, fault_class=FaultClass.NON_URGENT)
    for still_live in (True, False, None):
        result = orch.check_eden_silence(
            pending, elapsed_seconds=TEST_NON_URGENT_WINDOW_SECONDS + 1, fault_still_live=still_live
        )
        assert result.outcome not in ("HOLD", "SAFE_MODE"), (still_live, result)
    print("  ok: EDEN-silence — still never HOLDs or SAFE_MODEs, even with this exact fault's real SAFE_MODE already live")


def test_eden_silence_major_and_non_urgent_windows_are_independent():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    assert TEST_MAJOR_WINDOW_SECONDS < TEST_NON_URGENT_WINDOW_SECONDS

    major_pending = orch.send_to_eden(report(agent="ETHAN"), fault_class=FaultClass.MAJOR)
    non_urgent_pending = orch.send_to_eden(report(agent="LUNAE"), fault_class=FaultClass.NON_URGENT)

    midpoint = (TEST_MAJOR_WINDOW_SECONDS + TEST_NON_URGENT_WINDOW_SECONDS) / 2
    # Past the (shorter) major window, but not yet past the (longer)
    # non-urgent window: major fires, non-urgent does not.
    assert orch.check_eden_silence(major_pending, elapsed_seconds=midpoint).outcome == "HOLD"
    assert orch.check_eden_silence(non_urgent_pending, elapsed_seconds=midpoint) is None
    print("  ok: EDEN-silence — major's shorter window and non-urgent's longer window are honored independently")


# --- four-way sign-off --------------------------------------------------------

def test_signoff_all_four_confirm_in_any_order_releases():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    state = orch.start_signoff(report(), FaultClass.NON_URGENT)
    assert orch.confirm(state, SignOffParty.EDEN, True) is None
    assert orch.confirm(state, SignOffParty.HUMAN, True) is None
    assert orch.confirm(state, SignOffParty.ORIGINATING_AGENT, True) is None
    result = orch.confirm(state, SignOffParty.ORCHESTRATOR, True)
    assert result.outcome == "RELEASE" and result.reason == "four_way_signoff_complete", result
    print("  ok: sign-off — all four confirming, in any order, releases")


def test_signoff_major_fault_one_retest_then_terminal_hold():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    state = orch.start_signoff(report(), FaultClass.MAJOR)
    for party in SignOffParty:
        confirmed = party != SignOffParty.EDEN  # EDEN withholds
        result = orch.confirm(state, party, confirmed)
    assert result.outcome == "RETEST_REQUESTED" and result.reason == "signoff_gap", result

    # Retest: still one gap (major faults get exactly one retest).
    for party in SignOffParty:
        confirmed = party != SignOffParty.EDEN
        result = orch.confirm(state, party, confirmed)
    assert result.outcome == "HOLD" and result.reason == "major_signoff_failed", result
    print("  ok: sign-off — major fault, still gapped after one retest -> terminal HOLD, no override")


def test_signoff_boom_fault_never_gives_up_no_override():
    """Fault-clearing job (9 November 2026): BOOM gets no retest
    ladder and no give-up at all -- it must keep retesting
    indefinitely, never HOLD, never OVERRIDE_AVAILABLE, however many
    gaps occur. Checked past both the major and non-urgent terminal
    points (1 and 2 retests respectively) to prove it genuinely never
    terminates, not just "terminates later"."""
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    state = orch.start_signoff(report(), FaultClass.BOOM)
    for expected_retest_count in range(1, 6):
        for party in SignOffParty:
            confirmed = party != SignOffParty.HUMAN  # human withholds -- still waiting
            result = orch.confirm(state, party, confirmed)
        assert result.outcome == "RETEST_REQUESTED" and result.reason == "boom_signoff_gap", result
        assert state.retest_count == expected_retest_count, state.retest_count
    print("  ok: sign-off — boom fault retests indefinitely, no give-up, no override, past 5 gaps")


def test_signoff_non_urgent_fault_needs_double_retest_before_override():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    state = orch.start_signoff(report(), FaultClass.NON_URGENT)

    for party in SignOffParty:
        result = orch.confirm(state, party, party != SignOffParty.EDEN)
    assert result.outcome == "RETEST_REQUESTED", result  # retest #1

    for party in SignOffParty:
        result = orch.confirm(state, party, party != SignOffParty.EDEN)
    assert result.outcome == "RETEST_REQUESTED", result  # retest #2 (the "double retest")

    for party in SignOffParty:
        result = orch.confirm(state, party, party != SignOffParty.EDEN)
    assert result.outcome == "OVERRIDE_AVAILABLE" and result.reason == "non_urgent_signoff_failed", result
    print("  ok: sign-off — non-urgent fault needs a double retest before the override appears")


def test_signoff_override_unused_falls_to_hold_course():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    state = orch.start_signoff(report(), FaultClass.NON_URGENT)
    for _ in range(2):
        for party in SignOffParty:
            orch.confirm(state, party, party != SignOffParty.EDEN)
    result = orch.override_unused(state)
    assert result.outcome == "HOLD_COURSE" and result.reason == "non_urgent_override_unused", result
    print("  ok: sign-off — override left unused -> HOLD_COURSE (reduced speed), not a full stop")


def test_signoff_override_used_then_fault_gone_is_cleared():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    state = orch.start_signoff(report(), FaultClass.NON_URGENT)
    used = orch.use_override(state)
    assert used.outcome == "OVERRIDE_USED" and state.override_used is True
    result = orch.check_after_override(state, fault_still_present=False)
    assert result.outcome == "CLEARED_NO_ACTION" and result.reason == "override_rerun_cleared", result
    print("  ok: sign-off — after override, fault gone on rerun -> cleared")


def test_signoff_override_used_then_fault_persists_light_flags_repeat():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    state = orch.start_signoff(report(), FaultClass.NON_URGENT)
    orch.use_override(state)
    first = orch.check_after_override(state, fault_still_present=True)
    assert first.outcome == "FLAGGED" and first.reason == "override_rerun_fault_persists", first

    # The light flag repeats every cycle -- not a one-time flag.
    tick1 = orch.light_flag_tick(state)
    tick2 = orch.light_flag_tick(state)
    assert tick1.outcome == "FLAGGED" and tick2.outcome == "FLAGGED"
    light_flag_entries = [e for e in orch.decision_log() if "light flag" in e["detail"]]
    assert len(light_flag_entries) == 2, light_flag_entries
    print("  ok: sign-off — after override, fault persists -> flagged, then re-flagged every cycle")


# --- sign-off party availability (C8: missing sign-off means safe mode) ----

def test_signoff_availability_each_party_unavailable_triggers_safe_mode():
    """Each of the four parties, checked in turn, in its OWN window --
    not a single shared number (see TEST_SIGNOFF_HEARTBEAT_WINDOW_
    SECONDS)."""
    for missing_party in SignOffParty:
        orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
        state = orch.start_signoff(report(), FaultClass.NON_URGENT)
        window = TEST_SIGNOFF_HEARTBEAT_WINDOW_SECONDS[missing_party]
        result = orch.check_signoff_availability(
            state, missing_party, elapsed_since_ping_seconds=window + 1, responded=False
        )
        assert result.outcome == "SAFE_MODE", (missing_party, result)
        assert result.reason == f"signoff_party_unavailable_{missing_party.value.lower()}", result
    print("  ok: sign-off availability — any one of the four parties missing its own heartbeat window -> SAFE_MODE")


def test_signoff_availability_within_window_is_not_unavailable_yet():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    state = orch.start_signoff(report(), FaultClass.NON_URGENT)
    window = TEST_SIGNOFF_HEARTBEAT_WINDOW_SECONDS[SignOffParty.HUMAN]
    result = orch.check_signoff_availability(
        state, SignOffParty.HUMAN, elapsed_since_ping_seconds=window - 1, responded=False
    )
    assert result is None, result
    print("  ok: sign-off availability — still inside the party's own window is not yet unavailable")


def test_signoff_availability_answered_but_not_signed_is_retest_ladder_not_safe_mode():
    """SPEC.md: a party that answers but hasn't signed off is 'not
    confirmed' -- the normal retest ladder, NOT the unavailable rule.
    EDEN answers "no" here, well past what would be its own heartbeat
    window -- irrelevant, because it answered."""
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    state = orch.start_signoff(report(), FaultClass.MAJOR)
    result = None
    for party in SignOffParty:
        confirmed = party != SignOffParty.EDEN  # EDEN answers "no", not silence
        result = orch.confirm(state, party, confirmed)
    assert result.outcome == "RETEST_REQUESTED" and result.reason == "signoff_gap", result

    availability = orch.check_signoff_availability(
        state, SignOffParty.EDEN,
        elapsed_since_ping_seconds=TEST_SIGNOFF_HEARTBEAT_WINDOW_SECONDS[SignOffParty.EDEN] + 100,
        responded=True,
    )
    assert availability is None, availability
    assert state.safe_mode is False, state
    print("  ok: sign-off availability — answered (even 'no') is 'not confirmed', not unavailable")


def test_signoff_availability_ghost_mode_silence_never_counts():
    """Ghost mode (agents/ghost_mode.py) and escalation_watch.py both
    share this SAME orchestrator instance in the real sim (sim/
    run_sim_test.py's build_craft()), but only ever call decide() --
    never start_signoff(). Heavy ghost-mode-shaped traffic on this
    orchestrator, including plenty that would read as "EDEN did
    nothing"/disagreement, must never be mistaken for a real sign-off
    party going unavailable, because it has no SignOffState to attach
    to at all."""
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    ghost_report = report(agent="GRACIE")
    for _ in range(25):
        orch.decide(ghost_report, Severity.VIOLATED)  # ghost mode's own call pattern

    state = orch.start_signoff(report(agent="GRACIE"), FaultClass.BOOM)
    result = orch.check_signoff_availability(
        state, SignOffParty.ORCHESTRATOR, elapsed_since_ping_seconds=0.0, responded=True
    )
    assert result is None, result
    assert state.safe_mode is False, state
    print("  ok: sign-off availability — ghost-mode's own decide() traffic never counts toward a real party's availability")


def test_signoff_heartbeat_window_has_no_default():
    try:
        EscalationOrchestrator(
            eden_rules={}, own_rules={},
            major_fault_window_seconds=TEST_MAJOR_WINDOW_SECONDS,
            non_urgent_fault_window_seconds=TEST_NON_URGENT_WINDOW_SECONDS,
            light_flag_cycle_minutes=TEST_LIGHT_FLAG_CYCLE_MINUTES,
            # signoff_heartbeat_window_seconds intentionally omitted
        )
        assert False, "expected a TypeError -- signoff_heartbeat_window_seconds has no default"
    except TypeError:
        pass
    print("  ok: signoff_heartbeat_window_seconds is a required setting, no default")


def test_signoff_availability_is_terminal_once_triggered():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    state = orch.start_signoff(report(), FaultClass.NON_URGENT)
    window = TEST_SIGNOFF_HEARTBEAT_WINDOW_SECONDS[SignOffParty.HUMAN]
    first = orch.check_signoff_availability(
        state, SignOffParty.HUMAN, elapsed_since_ping_seconds=window + 1, responded=False
    )
    assert first.outcome == "SAFE_MODE", first
    assert state.safe_mode is True, state
    second = orch.check_signoff_availability(
        state, SignOffParty.HUMAN, elapsed_since_ping_seconds=window + 50, responded=False
    )
    assert second.outcome == "SAFE_MODE", second
    logged = [e for e in orch.decision_log() if "unavailable" in e["detail"]]
    assert len(logged) == 1, logged  # logged once, not re-logged every call
    print("  ok: sign-off availability — SAFE_MODE is terminal, logged once, not re-logged on repeat calls")


# --- ignored-agent check (CHESTER) ------------------------------------------

def test_ping_agent_confirmed_active():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    result = orch.ping_agent("LUNAE", responded=True)
    assert result.outcome == "CONFIRMED_ACTIVE" and result.reason == "ping_responded", result
    log = [e for e in orch.decision_log() if e["agent"] == "LUNAE"]
    assert log, "the ping attempt itself must be logged, not just its outcome"
    print("  ok: ping_agent — a response confirms the agent is active, logged")


def test_ping_agent_unresponsive():
    orch = make_orchestrator(AlwaysNominal(), AlwaysNominal())
    result = orch.ping_agent("LUNAE", responded=False)
    assert result.outcome == "UNRESPONSIVE" and result.reason == "ping_unanswered", result
    print("  ok: ping_agent — no response is logged as unresponsive, not silently dropped")


# --- logging: timestamp + originating agent on every entry -------------------

def test_every_log_entry_has_timestamp_and_agent():
    orch = make_orchestrator(AlwaysViolated(), AlwaysViolated())
    orch.intake(report(agent="GRACIE"))
    log = orch.decision_log()
    assert log, "expected at least one log entry"
    for entry in log:
        assert "timestamp" in entry and isinstance(entry["timestamp"], int)
        assert entry["agent"] == "GRACIE"
    print("  ok: logging — every decision entry carries a timestamp and originating agent")


def main():
    tests = [
        test_step3_intake_routes_through_triage_and_decide,
        test_step4_triage_classification,
        test_step5_decide_outcomes,
        test_step6_rerun_stable_result_escalates,
        test_step6_rerun_differs_then_stabilizes,
        test_step6_rerun_keeps_differing_escalates_regardless,
        test_step7_all_clear_releases,
        test_step8_any_dissent_goes_to_human,
        test_step9_process_count_floor,
        test_step9_timeout_floor,
        test_bypass_ethan_need_human_now,
        test_bypass_critical_malfunction,
        test_bypass_unknown_fault_class_counts_as_major,
        test_bypass_refused_for_non_urgent_fault,
        test_eden_silence_window_not_yet_elapsed,
        test_eden_silence_major_fault_holds_and_is_passed,
        test_eden_silence_non_urgent_fault_still_live_is_flagged,
        test_eden_silence_non_urgent_resolved_on_own_is_still_logged,
        test_eden_silence_non_urgent_unknown_liveness_treated_as_still_live,
        test_eden_silence_non_urgent_fault_never_holds_or_safe_modes,
        test_eden_silence_non_urgent_fault_never_safe_modes_even_when_real_safe_mode_is_live,
        test_eden_silence_unknown_fault_class_treated_as_major,
        test_eden_silence_major_and_non_urgent_windows_are_independent,
        test_signoff_all_four_confirm_in_any_order_releases,
        test_signoff_major_fault_one_retest_then_terminal_hold,
        test_signoff_boom_fault_never_gives_up_no_override,
        test_signoff_non_urgent_fault_needs_double_retest_before_override,
        test_signoff_override_unused_falls_to_hold_course,
        test_signoff_override_used_then_fault_gone_is_cleared,
        test_signoff_override_used_then_fault_persists_light_flags_repeat,
        test_signoff_availability_each_party_unavailable_triggers_safe_mode,
        test_signoff_availability_within_window_is_not_unavailable_yet,
        test_signoff_availability_answered_but_not_signed_is_retest_ladder_not_safe_mode,
        test_signoff_availability_ghost_mode_silence_never_counts,
        test_signoff_heartbeat_window_has_no_default,
        test_signoff_availability_is_terminal_once_triggered,
        test_ping_agent_confirmed_active,
        test_ping_agent_unresponsive,
        test_every_log_entry_has_timestamp_and_agent,
    ]
    for test in tests:
        test()
    print("All EscalationOrchestrator checks passed.")


if __name__ == "__main__":
    main()
