# bg_jobs/queue/job10_chester_slow_pattern.py
# Added 2026-12-31 -- Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Queue job 10 (Job 6, "Ccode update.txt", "JAY -- JOB 6 ANSWERS --
BUILD CHESTER SLOW PATTERNS"). The job's own build plan asks for "the
ESA-ADB rerun on the channels where leash never fired -- which ... is
ALL of them, all 105 monitored channels across both missions, both
settings, confirmed at full scale, not a handful." This is that
rerun: real ESA-ADB telemetry through a real GracieAgent + a real
ChesterAgent (now with the slow-pattern mechanism built this job),
checking whether CHESTER's new "noticed, never flagged" watch catches
the sustained jump activity leash's hard-duration mechanism never
does (real_data_tests/esa_adb/RESULTS.md: leash=0 on every one of the
105 monitored channels, both missions, both settings, while jump
fires in the millions per channel).

NOT a design change to GracieAgent or ChesterAgent -- both are used
exactly as built. This job only wires them together over real data
and records what CHESTER's own slow_pattern_history()/held_patterns()
say happened.

Deliberate simplifications from run_esa_adb_test_v2.py's full method,
each justified directly rather than just asserted:

- ONE reaction window, not three. jump's own detection
  (agents/gracie.py's _process_jump) never reads expected_causes at
  all -- only level does -- so a jump's timing and count are IDENTICAL
  across every reaction window. Context-checking (learn_context.py)
  is skipped entirely here for the same reason: it can only change
  which crossings get EXCUSED (logged instead of flagged), never
  which readings jump at all, and leash itself never reaches soft/
  hard in this dataset regardless (confirmed, not assumed -- see
  RESULTS.md), so there's nothing for an expected cause to loosen.
  Only level ever depends on expected_causes, and this job isn't
  scoring level.
- linked_channels/noise-band instrumentation also omitted for the
  same reason: both only matter to leash's settling exception or to
  jump-detection measurement, and leash never fires here either way.
- Daily clear_fault(reset_leash_timer=False) is still called, for
  parity with the proven method (latches must not run unbounded over
  a multi-year recording) -- but it has NO effect on jump counting:
  clear_fault() never touches _ChannelState.last_sample, the only
  state _process_jump reads.

Settings: both STRICT and LOOSE still run in full (jump_limit differs
between them, so jump counts genuinely differ -- confirmed in
RESULTS.md's own numbers, e.g. Mission1 jump=3,137,127 STRICT vs
3,136,455 LOOSE: close, but not identical).

CHESTER settings: sim-labelled fixture values, same scale already
used in sim/run_sim_test.py (not re-invented) -- refresh_period=600s
(SPEC.md's own "10 minutes is the intended starting value"),
window_layers=6 (1 hour of ghost memory), threshold=5, close_quiet_
layers=3. NOT real craft thresholds -- Jay's own answer, Job 6: "the
real value comes from real craft data later" (see ASSUMPTIONS.md
A88). Chosen before looking at any channel's real jump rate; not
retuned afterward regardless of what the results show.

Per declared slow pattern, this job also checks (not scored, purely
informational) whether that declaration's own moment fell inside a
real labelled Anomaly/Rare Event window in the TEST period, or
outside one (background) -- using the same label_at() convention
run_esa_adb_test.py already uses elsewhere. This is not a claim that
"inside a label" means "correctly caught" (CHESTER's slow-pattern
notice is not a fault verdict, and GRACIE's own level/jump/leash
scoring in the existing RESULTS.md already covers that question) --
it's one extra honest data point on whether declarations cluster
around real events or fire as undifferentiated background noise.

Expensive, comparable in shape to job7 but cheaper per channel: one
pass per channel/setting (not three), and no per-episode/scorecard
construction. Meant to run unattended, same as every other ESA-ADB
queue job -- do not babysit this interactively.

Results go to real_data_tests/esa_adb/results/ESA-Mission{1,2}-
slow-pattern.json -- new files, no existing results touched.
Checkpointed per channel (resumable, atomic write).

Run from the repo root:
    python -m bg_jobs.queue.job10_chester_slow_pattern
"""
import gc
import json
import os
import threading
import time

import numpy as np

from agents.chester import ChesterAgent
from agents.escalation_orchestrator import EscalationOrchestrator, SignOffParty
from agents.gracie import GracieAgent
from agents.gracie_rulebook import ChannelRule
from core.bus import EventBus

from real_data_tests.esa_adb.run_esa_adb_test import (
    DATA_DIR, RESULTS_DIR, MISSION_SPANS, CUTOFF_FRACTION, SETTINGS,
    LEASH_WINDOW_SECONDS, LEASH_SOFT_DURATION_SECONDS, LEASH_HARD_DURATION_SECONDS,
    load_channel_series, load_channels_csv, load_labels_for_channel, load_anomaly_types,
    label_at, LabelLookup, derive_rules,
)
from real_data_tests.esa_adb.run_esa_adb_test_v2 import current_working_set_bytes, _log_memory_periodically
from bg_jobs.queue.job7_esa_adb_all_channels_clockrule import all_monitored_channels

JOB_RESULTS_SUFFIX = "-slow-pattern.json"

# CHESTER settings for this rerun -- see module docstring. Sim-fixture
# scale, not a real craft threshold.
CHESTER_REFRESH_PERIOD_SECONDS = 600.0   # 10 minutes -- SPEC.md's own stated starting value
CHESTER_SLOW_PATTERN_WINDOW_LAYERS = 6   # 1 hour of ghost memory
CHESTER_SLOW_PATTERN_THRESHOLD = 5
CHESTER_SLOW_PATTERN_CLOSE_QUIET_LAYERS = 3
CHESTER_MAX_LAYERS = CHESTER_SLOW_PATTERN_WINDOW_LAYERS  # ghost memory kept exactly as deep as the pattern window

_SIGNOFF_HEARTBEAT_WINDOW_SECONDS = {party: 10.0 for party in SignOffParty}


def _channel_complete(channel_result):
    if channel_result is None or "error" in channel_result:
        return False
    return all(setting_name in channel_result for setting_name in SETTINGS)


def _atomic_write_results(results, results_path):
    tmp_path = results_path + ".tmp"
    with open(tmp_path, "w") as f:
        json.dump(results, f, default=str, indent=2)
    os.replace(tmp_path, results_path)


def _chester_nothing_is_irrelevant(entry):
    return False


def score_channel_slow_pattern(channel, rule_values, timestamps, values, labels, cutoff):
    """Runs one channel/setting's real readings through a real
    GracieAgent + a real ChesterAgent (slow patterns built this job),
    from the test period (t >= cutoff) onward -- same cutoff/
    Communication-Gap/daily-clear convention as score_channel_variant,
    minus the parts this job doesn't need (see module docstring)."""
    if any(rule_values[k] is None for k in
           ("level_high", "level_low", "jump_limit", "leash_slope_limit")):
        return {"skipped": "insufficient nominal training days to derive a limit"}

    rule = ChannelRule(
        name=channel, units="u",
        level_high=rule_values["level_high"], level_low=rule_values["level_low"],
        jump_limit=rule_values["jump_limit"],
        leash_window_seconds=LEASH_WINDOW_SECONDS,
        leash_slope_limit=rule_values["leash_slope_limit"],
        leash_soft_duration_seconds=LEASH_SOFT_DURATION_SECONDS,
        leash_hard_duration_seconds=LEASH_HARD_DURATION_SECONDS,
        stuck_window_seconds=LEASH_WINDOW_SECONDS, min_normal_noise=0.0,  # Stillness not exercised here
        level_fault_class=None, jump_fault_class=None, leash_soft_fault_class=None,
        leash_hard_fault_class=None, stillness_fault_class=None,
        clock_fault_class=None, clock_repeated_fault_class=None,
        clock_fault_repeat_count=3, clock_fault_repeat_window_seconds=60.0,
    )
    bus = EventBus(log_publishes=False)
    gracie = GracieAgent(bus, {channel: rule}, log_nominal_readings=False)
    orchestrator = EscalationOrchestrator(
        eden_rules={}, own_rules={},
        major_fault_window_seconds=5.0, non_urgent_fault_window_seconds=30.0,
        light_flag_cycle_minutes=15.0,
        signoff_heartbeat_window_seconds=_SIGNOFF_HEARTBEAT_WINDOW_SECONDS,
    )
    chester = ChesterAgent(
        bus, orchestrator, CHESTER_REFRESH_PERIOD_SECONDS, CHESTER_MAX_LAYERS,
        _chester_nothing_is_irrelevant,
        CHESTER_SLOW_PATTERN_WINDOW_LAYERS, CHESTER_SLOW_PATTERN_THRESHOLD,
        CHESTER_SLOW_PATTERN_CLOSE_QUIET_LAYERS,
        owning_agents={"GRACIE": gracie},
    )

    gap_lookup = LabelLookup(labels)
    test_labels = [(cat, s, e) for cat, s, e in labels if e >= cutoff and cat != "Communication Gap"]

    prior_day = None
    n_jump_events = 0
    n_readings = 0
    history_seen = 0
    for t, v in zip(timestamps, values):
        if t < cutoff:
            continue
        if gap_lookup.at(t) == "Communication Gap":
            continue
        day = t.date()
        if prior_day is not None and day != prior_day:
            gracie.clear_fault(reset_leash_timer=False)
        prior_day = day
        n_readings += 1

        gracie.process_readings({channel: v}, timestamp=t.timestamp())
        if gracie._last_readings[channel]["jump"]:
            n_jump_events += 1
        chester.tick(t.timestamp())

        history = chester._slow_pattern_history  # internal list, read-only here -- avoids a full copy every reading
        if len(history) > history_seen:
            for entry in history[history_seen:]:
                entry["inside_real_label"] = label_at(t, test_labels)
            history_seen = len(history)

    history = chester.slow_pattern_history()
    return {
        "rule": rule_values,
        "n_readings": n_readings,
        "n_jump_events": n_jump_events,
        "n_test_labels": len(test_labels),
        "slow_pattern_history": history,
        "n_declared": len(history),
        "n_declared_inside_real_label": sum(1 for h in history if h["inside_real_label"] is not None),
        "held_patterns_at_end": chester.held_patterns(),
    }


def run_mission_all(mission_zip, channel_limit_rows=None):
    """channel_limit_rows: ONLY for fast tiny-slice testing (never for
    the real queue run, which calls this with None) -- same convention
    as job7's run_mission_all."""
    prefix = mission_zip.replace(".zip", "")
    path = os.path.join(DATA_DIR, mission_zip)
    results_path = os.path.join(RESULTS_DIR, f"{prefix}{JOB_RESULTS_SUFFIX}")

    results = {}
    if os.path.exists(results_path):
        with open(results_path) as f:
            results = json.load(f)

    anomaly_types = load_anomaly_types(path, prefix)
    to_do = all_monitored_channels(mission_zip, prefix)
    start, end = MISSION_SPANS[mission_zip]
    cutoff = start + (end - start) * CUTOFF_FRACTION

    print(f"=== {mission_zip}: {len(to_do)} monitored channels, CHESTER slow-pattern rerun ===")

    for channel in to_do:
        if _channel_complete(results.get(channel)):
            print(f"{channel}: already done, skipping (resume).")
            continue
        t0 = time.time()
        try:
            timestamps, values = load_channel_series(path, prefix, channel)
            if channel_limit_rows is not None:
                timestamps, values = timestamps[:channel_limit_rows], values[:channel_limit_rows]
            values = np.asarray(values, dtype=np.float64)
            labels = load_labels_for_channel(path, prefix, anomaly_types, channel)
            rules = derive_rules(timestamps, values, labels, cutoff)

            existing = results.get(channel)
            channel_result = dict(existing) if existing is not None else {}
            channel_result.pop("error", None)
            channel_result["n_samples"] = len(values)

            for setting_name, rule_values in rules.items():
                if setting_name in channel_result:
                    continue  # already checkpointed -- resume, don't redo
                channel_result[setting_name] = score_channel_slow_pattern(
                    channel, rule_values, timestamps, values, labels, cutoff
                )
                results[channel] = channel_result
                _atomic_write_results(results, results_path)
                print(f"{channel}/{setting_name}: done -- checkpointed.")

            channel_result["elapsed_seconds"] = time.time() - t0
            results[channel] = channel_result
            _atomic_write_results(results, results_path)
            print(f"{channel}: done in {channel_result['elapsed_seconds']:.1f}s -- checkpointed.")
        except Exception as exc:
            elapsed = time.time() - t0
            channel_result = results.get(channel, {})
            channel_result["error"] = repr(exc)
            channel_result["elapsed_seconds"] = elapsed
            results[channel] = channel_result
            _atomic_write_results(results, results_path)
            print(f"{channel}: FAILED after {elapsed:.1f}s -- {exc!r}")

        timestamps = values = labels = None
        gc.collect()

    return results


def main():
    print("ESA-ADB CHESTER slow-pattern rerun (Job 6), ALL 105 monitored channels -- queue job 10.")
    stop_memlog = threading.Event()
    memlog_thread = threading.Thread(target=_log_memory_periodically, args=(stop_memlog,), daemon=True)
    memlog_thread.start()
    try:
        for mission in ["ESA-Mission1.zip", "ESA-Mission2.zip"]:
            run_mission_all(mission)
    finally:
        stop_memlog.set()


if __name__ == "__main__":
    main()
