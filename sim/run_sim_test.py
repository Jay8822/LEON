# sim/run_sim_test.py
# Added 2026-10-27 -- Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Runs the simulated LEON craft's faulted timeline through every
currently-built, currently-wired agent, TWICE (Jay's approved change
2): once with GRACIE's `expected_causes` always empty (she gets no
help from the craft's own plan) and once with the real per-sample
expected-cause sets the craft's own event schedule implies, fed
through her existing input -- same seed, same faults, same frozen
rule book both times, so the value of knowing the plan is measured,
not assumed.

ONE shared craft, not nine separate mini-harnesses: a single
EventBus, a single GracieAgent holding all nine channels (her real
design already supports a multi-channel rule book -- see
agents/gracie.py), a single EdenAgent/EscalationOrchestrator/
ChesterAgent/GhostModeHarness, and EthanAgent/LunaeAgent run exactly
as they are. This is more realistic than nine isolated channels (EDEN
only ever sees GRACIE's aggregate `system_health`, so a FAULT on any
one channel triggers the same real SAFE_MODE reaction a real craft
would see) and is what "exercise the full chain" (approved plan)
actually means.

GhostModeHarness (agents/ghost_mode.py) is reused exactly as it
already exists -- not rebuilt -- for the "orchestrator ->
EDEN/sign-off" leg: it already does precisely this (compare EDEN's
real reaction against what EscalationOrchestrator would have
decided), and its own module docstring already names the real,
narrow scope of what it does and doesn't cover (no rerun ladder, no
sign-off machinery -- none of that has anything to attach to without
real per-agent threshold data, same as today).

EscalationOrchestrator's own `eden_rules`/`own_rules` are empty dicts
here -- `decide()` (which GhostModeHarness calls) never consults them;
only `triage()` does, and ghost mode explicitly skips triage() by its
own documented design. `major_fault_window_seconds` /
`non_urgent_fault_window_seconds` / `light_flag_cycle_minutes` are
simulation test-fixture values (SPEC.md: "to be set from hardware
data, no default"), matched to this sim's own leash durations for
consistency, not claimed as real spacecraft numbers.

ISOLATION IS DEFERRED, NOT SCORED (approved plan): the Diagnostic
checklist doesn't exist yet. This only scores DETECTION (flagged or
not, and detection delay) and FALSE ALARMS, for every planted fault
and every normal event, in both runs.

EthanAgent/LunaeAgent run exactly as they currently are -- their
current simple mode/nav-state reporting only, never upgraded to
consume this sim's actual thrust/fuel_flow/velocity/attitude_rate
values in any detailed way. That gap is real and is stated plainly in
sim/RESULTS.md, not glossed over.
"""
import json
import os

from agents.chester import ChesterAgent
from agents.eden import EdenAgent
from agents.escalation_orchestrator import EscalationOrchestrator, SignOffParty
from agents.ethan_ai import EthanAgent
from agents.ghost_mode import GhostModeHarness
from agents.gracie import GracieAgent
from agents.lunae import LunaeAgent
from core.bus import EventBus

from sim.blueprint import EVENT_OWNERS, FAULT_CLASSES, FIX_LIST, STILLNESS_WINDOW_SECONDS
from sim.craft import build_clean_timeline, TOTAL_SECONDS, SCENARIO_SEED, _kick_offset
from sim.expected_cause_confirmation import ExpectedCauseConfirmation
from sim.fault_injection import inject_faults
from sim.fix_and_recover import FixAndRecover
from sim.human_signoff import HumanSignoff
from sim.rulebook import build_rule_book
from sim.standard_release import StandardRelease

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")

# Simulation test-fixture values for EscalationOrchestrator/CHESTER --
# matched to this sim's own leash durations for consistency, not real
# spacecraft numbers (see module docstring).
MAJOR_FAULT_WINDOW_SECONDS = 150.0
NON_URGENT_FAULT_WINDOW_SECONDS = 60.0
LIGHT_FLAG_CYCLE_MINUTES = 10.0
CHESTER_REFRESH_PERIOD_SECONDS = 600.0
CHESTER_MAX_LAYERS = 6
# Slow patterns (Job 6, 2026-12-31): sim-only labelled fixture values,
# same "no real numbers yet" convention as everything else in this
# file -- not claimed as real craft thresholds (Jay's answer 3: those
# come from real craft data later). Reused at CHESTER_MAX_LAYERS' own
# scale rather than invented fresh.
CHESTER_SLOW_PATTERN_WINDOW_LAYERS = CHESTER_MAX_LAYERS
CHESTER_SLOW_PATTERN_THRESHOLD = 5
CHESTER_SLOW_PATTERN_CLOSE_QUIET_LAYERS = 3
# Item 3b, Jay's approved change 6: same scale as CHESTER's own
# refresh period, not a new invented number -- a sim-only "how often
# a human actually checks in" delay, not a real spacecraft parameter.
HUMAN_RESPONSE_DELAY_SECONDS = CHESTER_REFRESH_PERIOD_SECONDS

# C8 (BUILD QUEUE FROM THE SAFETY CASE, 2026-12-30): how long each
# sign-off party may go unanswered before SPEC.md's "any party needed
# for a sign-off is unavailable -> safe mode" rule fires (Sign-off
# rules, last row). HUMAN is the only party sim/human_signoff.py
# actually waits on (ORCHESTRATOR/ORIGINATING_AGENT/EDEN confirm
# immediately, every tick -- no delay model of their own exists in
# this sim at all, same known gap as the rest of this file), so
# HUMAN's window is the only one that matters here; it must be
# strictly longer than HUMAN_RESPONSE_DELAY_SECONDS or the simulated
# human would always read as "unavailable" before HumanSignoff even
# finishes asking. Twice the response delay gives one full extra
# response cycle of margin -- reused at that scale, not an invented
# number. The other three are unreachable by construction here, so
# reused at the same scale too, for consistency only.
SIGNOFF_HEARTBEAT_WINDOW_SECONDS = {
    SignOffParty.HUMAN: HUMAN_RESPONSE_DELAY_SECONDS * 2,
    SignOffParty.ORCHESTRATOR: HUMAN_RESPONSE_DELAY_SECONDS,
    SignOffParty.ORIGINATING_AGENT: HUMAN_RESPONSE_DELAY_SECONDS,
    SignOffParty.EDEN: HUMAN_RESPONSE_DELAY_SECONDS,
}

# EDEN expected-boom-readings / fault-clearing job (9 November 2026,
# Ccode update.txt "JAY -- DESIGN DECIDED"). Neither is a ChannelRule
# field -- both are constructor parameters on their own new sim-only
# class (sim/expected_cause_confirmation.py, sim/standard_release.py),
# same reasoning as HUMAN_RESPONSE_DELAY_SECONDS above: GRACIE/EDEN's
# own ChannelRule is shared by every caller in the whole codebase,
# only these sim-only trackers need these values.
#
# CONFIRM_WINDOW_SECONDS: how long ExpectedCauseConfirmation waits for
# the ground truth to confirm an excused boom reading before raising.
# In this round's real run it never actually waits (GRACIE's own
# excusal and this check read the same EVENT_SCHEDULE, so confirmation
# is always immediate) -- same scale as HUMAN_RESPONSE_DELAY_SECONDS
# anyway, for whenever a future round's less-reliable owning agent
# genuinely needs to wait.
CONFIRM_WINDOW_SECONDS = CHESTER_REFRESH_PERIOD_SECONDS
# SETTLE_TIME_SECONDS: how long a channel must read back inside normal,
# continuously, before StandardRelease even asks EDEN. Reused from
# Stillness's own window -- she's GRACIE's slowest sense (needs a full
# window of samples before she can latch at all), so one Stillness
# window's worth of continuous normal readings is a reasoned floor for
# "genuinely settled", not a number invented fresh (same reuse the sim
# scorer's own grace constant already uses).
SETTLE_TIME_SECONDS = STILLNESS_WINDOW_SECONDS

# Fix-and-recover job (16 November 2026): how long after a fixed
# channel is released before GRACIE checks it again. Reused from
# HUMAN_RESPONSE_DELAY_SECONDS's own value (CHESTER_REFRESH_PERIOD_
# SECONDS) -- same sim-only "how often someone actually checks in"
# scale and reasoning, not a new invented number. A required
# constructor parameter on FixAndRecover itself, no default -- same
# "ChannelRule is shared by every caller, only this sim-only class
# needs this value" reasoning as every other sim-only tracker's own
# timing parameter.
RECHECK_TIME_SECONDS = CHESTER_REFRESH_PERIOD_SECONDS

# Queued item A (Ccode update.txt, 2026-11-06): score_faults() used to
# credit a catch anywhere from a fault's start to the end of the whole
# run. Bounded here to the fault's own start_s..end_s plus this grace --
# same scale as Stillness's own window, not a new invented number:
# Stillness is GRACIE's slowest sense (needs a full window of samples
# before she can latch at all), so crediting up to one Stillness window
# past the fault's stated end covers her own detection latency, nothing
# more. Comfortably under the tightest real gap between two faults
# (stuck_sensor's end to noisy_sensor's start, 1000s), so grace from one
# fault can never bleed into crediting the next.
FAULT_SCORE_GRACE_SECONDS = STILLNESS_WINDOW_SECONDS


# Item 3b (Jay's approved change 1): a kick's expected RANGE tracks
# its own ramp/decay shape at this exact second, not a flat range for
# the whole event window -- centered on the actual value GRACIE will
# read, with a tolerance that is generous enough to absorb the
# sensor's own ordinary noise riding on top of a CORRECTLY-sized
# kick, but tight enough to exclude sim/fault_injection.py's
# WRONG_BURN_SCALE=0.25 bad_engine_burn (a 4x difference from the
# normal scale=1.0 kicks -- comfortably outside either tolerance term
# below). The floor term keeps the tolerance meaningful even right at
# the start/end of a ramp, where the kick's own instantaneous offset
# is near zero.
#
# COMMISSIONING FINDING: the expected value must be anchored on the
# channel's ACTUAL reading right before the event starts, not the
# blueprint's fixed nominal baseline. These sensors' noise is an
# unbounded random walk (same reason real-data limits are derived
# from same-length chunks, Correction 1) -- by late in a 21,600s run
# it can have drifted tens of units away from nominal, so "nominal +
# kick shape" alone badly undershot a correctly-sized, late-timeline
# kick's actual expected value, and the real kick was wrongly
# rejected as "outside its expected size." Anchoring on the pre-event
# baseline (the actual reading at start_s-1) correctly separates "the
# kick's own size is right" from "the baseline has drifted," which is
# exactly the distinction this check needs to make.
EXPECTED_KICK_TOLERANCE_FRACTION = 0.4   # x the kick's own peak
EXPECTED_KICK_TOLERANCE_FLOOR_MULTIPLE = 5.0  # x the channel's own jump_limit


def event_baselines(events, values):
    """{event_name: {channel: value right before the event started}}
    -- computed once, not per sample, since it never changes while
    scoring a fixed, already-injected series."""
    baselines = {}
    for ev in events:
        baselines[ev["name"]] = {
            channel: values[channel][max(ev["start_s"] - 1, 0)]
            for channel in ev.get("kick_peaks", {})
        }
    return baselines


def active_expected_causes(events, second_offset, rule_book, baselines):
    """{channel: (low, high) or None} -- per Jay's approved change 1.
    "kick" effects get a real size-checked range tracking the kick's
    own shape, anchored on the channel's actual pre-event baseline
    (see module comment above); "jitter"/"zero" effects keep None (no
    known size to check against, and no wrong-magnitude fault variant
    tests them this round) -- see agents/gracie.py module docstring,
    point 13."""
    active = {}
    for ev in events:
        if not (ev["start_s"] <= second_offset < ev["end_s"]):
            continue
        for channel in ev["affected_channels"]:
            effect = ev["effects"][channel]
            if effect != "kick":
                active[channel] = None
                continue
            peak = ev["kick_peaks"][channel]
            baseline = baselines[ev["name"]][channel]
            offset = _kick_offset(ev["start_s"], ev["duration_s"], peak, second_offset)
            rule = rule_book[channel]
            tolerance = max(
                EXPECTED_KICK_TOLERANCE_FRACTION * abs(peak),
                EXPECTED_KICK_TOLERANCE_FLOOR_MULTIPLE * rule.jump_limit,
            )
            expected_value = baseline + offset
            active[channel] = (expected_value - tolerance, expected_value + tolerance)
    return active


def active_expected_cause_owners(events, second_offset):
    """{channel: owner_name or None} for whichever expected cause is
    active for that channel THIS second -- EDEN expected-boom-
    readings job (9 November 2026). Mirrors active_expected_causes()'s
    own iteration exactly, looking up sim/blueprint.py's EVENT_OWNERS
    by the active event's kind instead of computing a size/tolerance
    range. A channel with no active event at all simply has no entry
    here, same as active_expected_causes()."""
    owners = {}
    for ev in events:
        if not (ev["start_s"] <= second_offset < ev["end_s"]):
            continue
        for channel in ev["affected_channels"]:
            owners[channel] = EVENT_OWNERS.get(ev["kind"])
    return owners


def build_craft(rule_book, events, faults, recovered_values):
    bus = EventBus()
    gracie = GracieAgent(bus, rule_book)
    # Item C: EDEN's own fault-class table is sim/blueprint.py's SAME
    # FAULT_CLASSES, unmodified -- point 2 of Jay's approval, EDEN's
    # copy covers GRACIE's real table only this round. Fault-clearing
    # job (9 November 2026): her level_bounds_table is the SAME
    # level_high/level_low every channel's own ChannelRule already
    # carries -- a separate, similarly narrow copy, not the whole rule.
    eden = EdenAgent(
        bus, fault_class_table=FAULT_CLASSES,
        level_bounds_table={ch: (rule.level_low, rule.level_high) for ch, rule in rule_book.items()},
    )
    bus.subscribe("telemetry/health", eden.on_health_event)
    orchestrator = EscalationOrchestrator(
        eden_rules={}, own_rules={},
        major_fault_window_seconds=MAJOR_FAULT_WINDOW_SECONDS,
        non_urgent_fault_window_seconds=NON_URGENT_FAULT_WINDOW_SECONDS,
        light_flag_cycle_minutes=LIGHT_FLAG_CYCLE_MINUTES,
        signoff_heartbeat_window_seconds=SIGNOFF_HEARTBEAT_WINDOW_SECONDS,
    )
    chester = ChesterAgent(
        bus, orchestrator,
        refresh_period_seconds=CHESTER_REFRESH_PERIOD_SECONDS,
        max_layers=CHESTER_MAX_LAYERS,
        is_irrelevant=lambda item: False,
        slow_pattern_window_layers=CHESTER_SLOW_PATTERN_WINDOW_LAYERS,
        slow_pattern_threshold=CHESTER_SLOW_PATTERN_THRESHOLD,
        slow_pattern_close_quiet_layers=CHESTER_SLOW_PATTERN_CLOSE_QUIET_LAYERS,
        # Job 6, Jay's answer 6: generic lookup, only GRACIE wired in --
        # she's the only agent in this sim that announces on
        # "chester/watch" at all.
        owning_agents={"GRACIE": gracie},
    )
    ghost = GhostModeHarness(bus, eden, orchestrator)
    ethan = EthanAgent(bus)
    lunae = LunaeAgent(bus)
    # Fault-clearing job (9 November 2026): HumanSignoff is now BOOM-
    # only (needs eden for its own _is_boom() check); StandardRelease
    # handles MAJOR/NON_URGENT; ExpectedCauseConfirmation is part A's
    # owning-agent ask-and-wait, ticked alongside both.
    # R2B: boom release's own settled-value check reuses SETTLE_TIME_
    # SECONDS unchanged -- the SAME confirm_settled() check and the
    # same reasoned floor (one Stillness window) StandardRelease
    # already uses below, not a separately invented number.
    human = HumanSignoff(gracie, eden, orchestrator, faults, HUMAN_RESPONSE_DELAY_SECONDS, SETTLE_TIME_SECONDS)
    standard_release = StandardRelease(gracie, eden, faults, SETTLE_TIME_SECONDS)
    expected_cause_confirmation = ExpectedCauseConfirmation(
        gracie, eden, events, EVENT_OWNERS, CONFIRM_WINDOW_SECONDS,
    )
    # Fix-and-recover job (16 November 2026): mutual sign-off on a
    # pre-approved fix, the sim-stand-in "switch," and the post-release
    # re-check -- see sim/fix_and_recover.py's own module docstring.
    # Recovery itself is just `standard_release` above, reused unchanged.
    fix_and_recover = FixAndRecover(
        gracie, eden, faults, FIX_LIST, recovered_values, RECHECK_TIME_SECONDS,
    )
    return {
        "bus": bus, "gracie": gracie, "eden": eden, "orchestrator": orchestrator,
        "chester": chester, "ghost": ghost, "ethan": ethan, "lunae": lunae, "human": human,
        "standard_release": standard_release, "expected_cause_confirmation": expected_cause_confirmation,
        "fix_and_recover": fix_and_recover,
    }


def run_scored(rule_book, timestamps, values, events, faults, use_expected_causes, clean_values=None):
    """clean_values: the fault-free timeline for the SAME seed, used
    only as fix-and-recover's "switch to the backup battery" stand-in
    (sim/fix_and_recover.py's own module docstring) -- defaults to
    `values` itself when omitted (run_commissioning_check's own call
    has no faults at all, so there is nothing to ever switch, and
    `values` already IS the clean series there)."""
    craft = build_craft(rule_book, events, faults, clean_values if clean_values is not None else values)
    gracie = craft["gracie"]
    per_channel_log = {ch: [] for ch in rule_book}
    aggregate_log = []
    start = timestamps[0]
    baselines = event_baselines(events, values) if use_expected_causes else None
    for i, t in enumerate(timestamps):
        second_offset = (t - start).total_seconds()
        # Fix-and-recover job: a channel on the backup reads from the
        # recovered series instead of the (unmodified) faulted one --
        # values[ch] itself is never mutated, so it stays correct for
        # the SECOND run_scored() call this same faulted-values dict is
        # reused for (without_expected_causes / with_expected_causes).
        readings = {}
        for ch in rule_book:
            recovered = craft["fix_and_recover"].recovered_value(ch, i)
            readings[ch] = recovered if recovered is not None else values[ch][i]
        expected = active_expected_causes(events, second_offset, rule_book, baselines) if use_expected_causes else None
        # Fault-clearing job: the owner lookup only matters alongside
        # expected_causes itself -- no cause active, no owner to echo.
        owners = active_expected_cause_owners(events, second_offset) if use_expected_causes else None
        gracie.process_readings(readings, timestamp=t.timestamp(), expected_causes=expected,
                                 expected_cause_owners=owners)
        craft["chester"].tick(second_offset)  # Job 6's slow-pattern watch (and ghost-memory refresh) -- see module docstring
        craft["human"].tick(second_offset)  # Item 3b: may clear_fault() a released channel this cycle (BOOM only)
        for channel, value in craft["human"].released_this_tick:
            craft["ghost"].ghost_check_release(channel, value, real_released=True, second_offset=second_offset)
        craft["standard_release"].tick(second_offset)  # fault-clearing job: MAJOR/NON_URGENT release
        craft["expected_cause_confirmation"].tick(second_offset)  # EDEN expected-boom-readings job
        craft["fix_and_recover"].tick(second_offset)  # fix-and-recover job: propose/sign off/release/re-check
        for channel, value in craft["fix_and_recover"].released_this_tick:
            craft["ghost"].ghost_check_release(channel, value, real_released=True, second_offset=second_offset)
        for check in craft["fix_and_recover"].fix_checks_this_tick:
            craft["ghost"].ghost_check_fix(
                check["channel"], check["value"],
                fault_still_live=check["fault_still_live"], real_approved=check["real_approved"],
            )
        for ch in rule_book:
            last = gracie._last_readings[ch]
            cs = gracie._states[ch]  # per-sense activity flags, for the Item 3b-ordered re-score below
            per_channel_log[ch].append({
                "sample_index": i, "severity": last["severity"], "jump_event": bool(last["jump"]),
                "level_active": bool(cs.level_crossing_active),
                "leash_soft_active": bool(cs.soft_active), "leash_hard_active": bool(cs.hard_active),
                "stillness_active": bool(cs.stillness_active),
            })
        aggregate_log.append({
            "sample_index": i, "health_state": gracie.health_state, "eden_status": craft["eden"].status,
        })
    return per_channel_log, aggregate_log, craft


#: Per-sense activity flag per log entry, and whether that sense ever
#: latches to FAULT on its own (jump never does; Stillness has no
#: WARNING-first stage, so its own "noticed" and "flagged" coincide --
#: see sim/RESULTS.md's Item-3b-ordered re-score section for why).
_SENSE_ACTIVE_KEY = {
    "level": "level_active", "jump": "jump_event",
    "leash": "leash_soft_active",  # leash's own "noticed" is the SOFT edge; hard is its "flagged"
    "stillness": "stillness_active",
}


def _sense_noticed_flagged(window):
    """Per sense AND combined, over one window (a slice of one
    channel's per_channel_log): first sample index where that sense
    was "noticed" (logged -- any activity, WARNING-level or above) and
    where it was "flagged" (latched FAULT), or None/None if it never
    was. Mirrors real_data_tests/esa_adb/'s own caught_logged/
    caught_flagged scorecard convention, extended per-sense here since
    GRACIE now has four independent senses, not three. "Flagged" is
    read off severity==FAULT at the sample where the sense was active
    -- the rolled-up latch is shared across senses, so this is the
    best available attribution, not a claim that only that one sense
    contributed to severity at that exact sample."""
    out = {}
    for sense, active_key in _SENSE_ACTIVE_KEY.items():
        noticed_idx = next((e["sample_index"] for e in window if e[active_key]), None)
        if sense == "jump":
            flagged_idx = None  # jump never latches -- see module docstring, point 3
        elif sense == "leash":
            flagged_idx = next((e["sample_index"] for e in window if e["leash_hard_active"]), None)
        else:
            flagged_idx = next(
                (e["sample_index"] for e in window if e[active_key] and e["severity"] == "FAULT"), None
            )
        out[sense] = {"noticed_sample_index": noticed_idx, "flagged_sample_index": flagged_idx}
    # Combined noticed must include jump -- it never touches severity at
    # all (never latches, by design), so a severity-only check would
    # silently miss exactly the jump-only case this re-score exists to
    # surface (see module docstring; Jay's own wording: "any WARNING,
    # jump, leash-soft or other logged event"). Caught by checking this
    # against the known noisy_sensor/fresh-seed case before trusting it.
    combined_noticed = min(
        (idx["noticed_sample_index"] for idx in out.values() if idx["noticed_sample_index"] is not None),
        default=None,
    )
    combined_flagged = next((e["sample_index"] for e in window if e["severity"] == "FAULT"), None)
    out["combined"] = {"noticed_sample_index": combined_noticed, "flagged_sample_index": combined_flagged}
    return out


def score_faults(per_channel_log, faults, grace_seconds=FAULT_SCORE_GRACE_SECONDS):
    """For each planted fault, per sense AND combined: the first
    sample index (if any) where that sense was noticed (logged) and
    where it was flagged (latched FAULT), each as a delay in seconds
    from the fault's own start_s. None/None (reported as MISSED for
    that sense) if it never fired before the run ends. Jay's ordered
    re-score (Ccode update.txt, "RE-SCORE THE SIM") -- noticed and
    flagged are genuinely different questions (see sim/RESULTS.md's
    noisy_sensor finding: a fault that only ever shows up as repeated
    jump events scored as flat-out "missed" under the old, flagged-
    only scoring, even though it was noticed almost continuously).

    Queued item A: a catch only counts inside the fault's own window
    (start_s..end_s) plus grace_seconds -- the previous, unbounded
    version credited a catch anywhere up to the end of the entire run.
    Real regression, not hypothetical: seed_201's noisy_sensor fault
    (fuel_flow, window 12667..14467) scored flagged=True at delay 8411s
    under the old code -- that's sample 21078, which is fuel_flow
    latching FAULT 6611s AFTER noisy_sensor's own window closed, for a
    reason unrelated to this fault (score_background_false_alarms
    already (and correctly) counts that same sample as a background
    false alarm). One real FAULT sample, double-counted under two
    contradictory labels. See run_sim_test_test.py.

    Separately: no credit at all if the channel was already latched
    FAULT the sample before the fault started -- that's a pre-existing
    false latch continuing, not this fault being caught. No fault in
    seed_201 happens to start this way (checked directly, all 4 begin
    from NOMINAL); covered by a synthetic fixture in
    run_sim_test_test.py instead."""
    results = []
    for f in faults:
        channel = f["channel"].split(",")[0]  # ground-truth primary channel
        start_idx = f["start_s"]
        end_idx = int(f["end_s"] + grace_seconds)  # grace is a float (Stillness's own window); slicing needs int
        already_latched = start_idx > 0 and per_channel_log[channel][start_idx - 1]["severity"] == "FAULT"
        if already_latched:
            per_sense = {
                sense: {"noticed_sample_index": None, "flagged_sample_index": None}
                for sense in (*_SENSE_ACTIVE_KEY, "combined")
            }
        else:
            per_sense = _sense_noticed_flagged(per_channel_log[channel][start_idx:end_idx])
        entry = {"fault": f["name"], "channel": channel, "already_latched": already_latched, "senses": {}}
        for sense, idx in per_sense.items():
            noticed, flagged = idx["noticed_sample_index"], idx["flagged_sample_index"]
            entry["senses"][sense] = {
                "noticed": noticed is not None,
                "noticed_delay_seconds": (noticed - start_idx) if noticed is not None else None,
                "flagged": flagged is not None,
                "flagged_delay_seconds": (flagged - start_idx) if flagged is not None else None,
            }
        results.append(entry)
    return results


def score_false_alarms(per_channel_log, events):
    """For every normal event, for every channel it affects, per sense
    AND combined: was it noticed (logged) and/or flagged (latched
    FAULT) at any point during the event's own window (start_s..
    end_s)? Reported per event/channel, not aggregated away."""
    results = []
    for ev in events:
        for ch in ev["affected_channels"]:
            window = per_channel_log[ch][ev["start_s"]:ev["end_s"]]
            per_sense = _sense_noticed_flagged(window)
            entry = {"event": ev["name"], "channel": ch, "senses": {}}
            for sense, idx in per_sense.items():
                entry["senses"][sense] = {
                    "noticed": idx["noticed_sample_index"] is not None,
                    "flagged": idx["flagged_sample_index"] is not None,
                }
            # Backward-compatible top-level fields (combined/flagged), same meaning as before this round.
            entry["false_alarmed"] = entry["senses"]["combined"]["flagged"]
            results.append(entry)
    return results


def score_safe_state_time(aggregate_log):
    """Item C, step 8: time (one aggregate_log entry == one second,
    1Hz) spent in each of EDEN's real reactions. MONITORING is split
    further into truly-nominal vs. non-urgent-flagged (GRACIE's own
    aggregate health_state tells the two apart; EDEN's own `status`
    string doesn't distinguish them) -- so this buckets by fault
    class in substance: MONITORING_NOMINAL (nothing wrong),
    MONITORING_NON_URGENT_FLAGGED (non-urgent, flagged and logged,
    craft keeps running), HOLD (major), SAFE_MODE (boom)."""
    buckets = {"IDLE": 0, "MONITORING_NOMINAL": 0, "MONITORING_NON_URGENT_FLAGGED": 0, "HOLD": 0, "SAFE_MODE": 0}
    for e in aggregate_log:
        status = e["eden_status"]
        if status == "MONITORING":
            key = "MONITORING_NOMINAL" if e["health_state"] == "NOMINAL" else "MONITORING_NON_URGENT_FLAGGED"
        else:
            key = status
        buckets[key] = buckets.get(key, 0) + 1
    return buckets


def score_background_false_alarms(per_channel_log, events, faults, total_seconds):
    """Every FAULT sample on every channel, OUTSIDE any event's or
    fault's own window -- surfaces exactly the kind of baseline false
    alarm sim/COMMISSIONING.md's third finding already found and
    accepted (battery_voltage, fuel_flow), reported here as part of
    the real scored result, not hidden."""
    covered = {}
    for ev in events:
        for ch in ev["affected_channels"]:
            covered.setdefault(ch, []).append((ev["start_s"], ev["end_s"]))
    for f in faults:
        for ch in f["channel"].split(","):
            covered.setdefault(ch, []).append((f["start_s"], f["end_s"]))

    results = {}
    for ch, log in per_channel_log.items():
        windows = covered.get(ch, [])
        count = 0
        first_idx = None
        for entry in log:
            if entry["severity"] != "FAULT":
                continue
            i = entry["sample_index"]
            if any(lo <= i < hi for lo, hi in windows):
                continue
            count += 1
            if first_idx is None:
                first_idx = i
        if count:
            results[ch] = {"background_false_fault_samples": count, "first_sample_index": first_idx}
    return results


def run_commissioning_check(rule_book, blueprint, scenario_seed):
    """Clean (fault-free) timeline, with_expected_causes only -- the
    sanity gate Jay's approved change 3 asks every re-test seed to
    pass. blueprint.py/rulebook.py are FROZEN after the checkpoint
    commit, so any finding here is reported, never fixed."""
    timestamps, clean_values, events = build_clean_timeline(rule_book, blueprint, seed=scenario_seed)
    per_channel_log, _agg, _craft = run_scored(rule_book, timestamps, clean_values, events, [], True)
    false_alarms = score_false_alarms(per_channel_log, events)
    background = score_background_false_alarms(per_channel_log, events, [], TOTAL_SECONDS)
    n_false = sum(1 for a in false_alarms if a["false_alarmed"])
    return {
        "false_alarms_on_normal_events": n_false, "total_normal_events": len(false_alarms),
        "false_alarmed_detail": [a for a in false_alarms if a["false_alarmed"]],
        "background_false_alarms": background,
    }


def run_scenario(rule_book, blueprint, scenario_seed, timing_seed):
    """One full scenario: commissioning check on this seed (reported,
    not fixed), then the faulted, scored comparison (without/with
    expected_causes)."""
    commissioning = run_commissioning_check(rule_book, blueprint, scenario_seed)
    print(f"  commissioning check: {commissioning['false_alarms_on_normal_events']}/"
          f"{commissioning['total_normal_events']} false alarms on normal events "
          f"(frozen blueprint/rule book -- reported as-is, not corrected)")

    timestamps, clean_values, events = build_clean_timeline(rule_book, blueprint, seed=scenario_seed)
    faulted_values, faults = inject_faults(
        timestamps, clean_values, rule_book, TOTAL_SECONDS, events=events, timing_seed=timing_seed
    )

    scenario_report = {"faults": faults, "events": events, "commissioning_check": commissioning, "runs": {}}
    for label, use_expected in (("without_expected_causes", False), ("with_expected_causes", True)):
        print(f"  --- {label} ---")
        per_channel_log, aggregate_log, craft = run_scored(
            rule_book, timestamps, faulted_values, events, faults, use_expected, clean_values=clean_values
        )
        fault_scores = score_faults(per_channel_log, faults)
        fault_scores_grace_zero = score_faults(per_channel_log, faults, grace_seconds=0)
        false_alarm_scores = score_false_alarms(per_channel_log, events)
        background = score_background_false_alarms(per_channel_log, events, faults, TOTAL_SECONDS)

        eden_safe_mode_samples = sum(1 for e in aggregate_log if e["eden_status"] == "SAFE_MODE")
        safe_state_time = score_safe_state_time(aggregate_log)
        ghost_log = craft["ghost"].comparison_log()
        ghost_disagreements = [g for g in ghost_log if not g["agree"]]
        # R2B: R2's own finding was that job11's report only ever kept
        # the disagreement COUNT for RELEASE_CHECK comparisons, never
        # the comparison records themselves -- discarded every time,
        # so a disagreement could never be re-examined without a rerun.
        # ghost_check_release() (agents/ghost_mode.py) now carries
        # enough on every entry (timestamp, value, bound) to fix that;
        # tagged with this scenario's own seeds here, since ghost mode
        # itself has no idea what seed it's running under.
        release_check_disagreements = [
            dict(g, scenario_seed=scenario_seed, timing_seed=timing_seed)
            for g in ghost_disagreements if g["health"] == "RELEASE_CHECK"
        ]
        # Fault-clearing job (9 November 2026): every question/answer,
        # logged (Jay's own rule) -- pulled into the report so the
        # mechanisms' real activity is visible, not just inferred from
        # before/after numbers.
        confirmation_log = craft["expected_cause_confirmation"].question_log()
        release_log = craft["standard_release"].question_log()
        fix_and_recover_log = craft["fix_and_recover"].question_log()
        # Job 6's slow-pattern watch, now actually ticking in the sim
        # (R3, BUILD QUEUE ROUND 2): every fresh pattern CHESTER ever
        # declared, plus whatever's still open/held at the run's end --
        # CHESTER has no authority, this is observation only (see
        # agents/chester.py's module docstring, point 6).
        chester_slow_pattern_history = craft["chester"].slow_pattern_history()
        chester_held_patterns = craft["chester"].held_patterns()

        scenario_report["runs"][label] = {
            "fault_detection": fault_scores,
            "fault_detection_grace_zero": fault_scores_grace_zero,
            "false_alarms_on_normal_events": false_alarm_scores,
            "background_false_alarms": background,
            "eden_safe_mode_sample_count": eden_safe_mode_samples,
            "safe_state_time": safe_state_time,
            "ghost_mode_comparisons": len(ghost_log),
            "ghost_mode_disagreements": len(ghost_disagreements),
            "release_check_disagreements": release_check_disagreements,
            "expected_cause_confirmation_log": confirmation_log,
            "standard_release_log": release_log,
            "fix_and_recover_log": fix_and_recover_log,
            "chester_slow_pattern_history": chester_slow_pattern_history,
            "chester_held_patterns_at_end": chester_held_patterns,
        }
        for fs in fault_scores:
            combined = fs["senses"]["combined"]
            per_sense = ", ".join(
                f"{s}={'N' if v['noticed'] else '-'}{'F' if v['flagged'] else '-'}"
                for s, v in fs["senses"].items() if s != "combined"
            )
            print(f"    {fs['fault']} ({fs['channel']}): combined noticed="
                  f"{combined['noticed_delay_seconds']} flagged={combined['flagged_delay_seconds']} "
                  f"[{per_sense}]")
        n_false = sum(1 for a in false_alarm_scores if a["false_alarmed"])
        print(f"    false alarms on normal events: {n_false}/{len(false_alarm_scores)}")
        print(f"    background false alarms (channels): {list(background.keys())}")
        print(f"    EDEN SAFE_MODE samples: {eden_safe_mode_samples}")
        print(f"    safe-state time: {safe_state_time}")
        print(f"    ghost mode: {len(ghost_log)} comparisons, {len(ghost_disagreements)} disagreements "
              f"({len(release_check_disagreements)} RELEASE_CHECK)")
        n_confirmed = sum(1 for e in confirmation_log if e["outcome"] == "confirmed")
        n_raised = sum(1 for e in confirmation_log if e["outcome"].startswith("raised"))
        print(f"    expected-cause confirmation: {n_confirmed} confirmed, {n_raised} raised, "
              f"{len(confirmation_log)} log entries")
        n_released = sum(1 for e in release_log if e["outcome"] == "released")
        print(f"    standard release: {n_released} channels released, {len(release_log)} log entries")
        n_fixed = sum(1 for e in fix_and_recover_log if e["outcome"] == "fix_applied")
        n_fix_failed = sum(1 for e in fix_and_recover_log if e["outcome"] == "fix_failed_passed_to_human")
        n_recheck_passed = sum(1 for e in fix_and_recover_log if e["outcome"] == "recheck_passed")
        print(f"    fix-and-recover: {n_fixed} fixed, {n_fix_failed} fix failed, "
              f"{n_recheck_passed} recheck passed, {len(fix_and_recover_log)} log entries")
        print(f"    CHESTER slow patterns: {len(chester_slow_pattern_history)} declared, "
              f"{len(chester_held_patterns)} still held at run end")
    return scenario_report


# Item 3b re-testing (Jay: same seed for a direct before/after, THEN
# fresh seeds never seen before, with new fault timings -- see
# Ccode update.txt). timing_seed=None on the first entry reproduces
# the original round's exact fault placement.
SCENARIOS = [
    ("same_seed", SCENARIO_SEED, None),
    ("fresh_seed_1", 101, 101),
    ("fresh_seed_2", 102, 102),
    ("fresh_seed_3", 103, 103),
    ("fresh_seed_4", 104, 104),  # Item C, step 8: at least one brand-new seed, never used before
]


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    rule_book, blueprint = build_rule_book()  # frozen, derived once, reused across every scenario

    report = {"scenarios": {}}
    for label, scenario_seed, timing_seed in SCENARIOS:
        print(f"=== Scenario: {label} (scenario_seed={scenario_seed}, timing_seed={timing_seed}) ===")
        report["scenarios"][label] = run_scenario(rule_book, blueprint, scenario_seed, timing_seed)

    with open(os.path.join(OUT_DIR, "sim_results.json"), "w") as f:
        json.dump(report, f, indent=2, default=str)
    print(f"\nWritten to {os.path.join(OUT_DIR, 'sim_results.json')}")


if __name__ == "__main__":
    main()
