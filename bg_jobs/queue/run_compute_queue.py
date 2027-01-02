# bg_jobs/queue/run_compute_queue.py
# Added 2026-10-28 -- Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Runs all 5 "keep the laptop working while usage is low" jobs
(Ccode update.txt) back to back, ONE AT A TIME, never concurrently --
this machine has 6GB RAM and has crashed from memory pressure
multiple times this session. If a job fails, logs it plainly and
moves to the NEXT job -- never retries blindly, never lets one
failure block the rest of the queue.

Launch via the existing detached mechanism (bg_jobs/run_detached.bat,
Task Scheduler), exactly like every other long job this session:

    schtasks /Create /TN "LEON_compute_queue" /TR "\"<repo path>\bg_jobs\run_detached.bat\" compute_queue bg_jobs.queue.run_compute_queue" /SC ONCE /ST 23:59 /F
    schtasks /Run /TN "LEON_compute_queue"

Each job already does its own internal checkpointing (per seed/
channel/year/battery) and writes its own result file under
bg_jobs/queue/out/ or real_data_tests/esa_adb/results/ (job 2 only,
kept separate from the existing 16-channel files) -- this runner adds
one more thing on top: a single queue-level log
(bg_jobs/queue/out/queue_status.json) recording which jobs have
started/finished/failed, so progress can be checked at a glance
without reading every job's own log.

Run from the repo root (normally via the detached wrapper above, not
directly):
    python -m bg_jobs.queue.run_compute_queue
"""
import datetime
import json
import os
import sys
import traceback

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
STATUS_PATH = os.path.join(OUT_DIR, "queue_status.json")

# (status key, module name, one-line description) -- run in this
# fixed order. Module, not a direct import, so one job's import-time
# error can't take down the ones after it either.
JOBS = [
    ("job1_sim_50seeds", "bg_jobs.queue.job1_sim_50seeds",
     "Sim, 50 fresh seeds (201-250), frozen Item-C rule book"),
    ("job2_esa_adb_all_channels", "bg_jobs.queue.job2_esa_adb_all_channels",
     "ESA-ADB v2 method on all monitored channels not in the original 16"),
    ("job3_mars_express_kicks", "bg_jobs.queue.job3_mars_express_kicks",
     "Mars Express expected-kicks measurement, look only"),
    ("job4_battery_ageing", "bg_jobs.queue.job4_battery_ageing",
     "NASA battery ageing measurement, look only"),
    ("job5_cpp_proof_bigger", "bg_jobs.queue.job5_cpp_proof_bigger",
     "C++ proof on full channel_62 plus channel_63/64/65"),
    ("job6_per_event_catch_rate", "bg_jobs.queue.job6_per_event_catch_rate",
     "Per-event catch rate, all 105 monitored channels, STRICT/LOOSE"),
    # 2026-11-06 rerun batch ("SMALL BUILD NOW, THEN ALL RERUNS IN THE BACKGROUND") --
    # appended, not inserted, so jobs 1-6 above (all already SUCCESS) are never re-touched.
    ("job7_esa_adb_all_channels_clockrule", "bg_jobs.queue.job7_esa_adb_all_channels_clockrule",
     "ESA-ADB v2 method, all 105 monitored channels, clock-health rerun"),
    ("job8_per_event_catch_rate_clockrule", "bg_jobs.queue.job8_per_event_catch_rate_clockrule",
     "Per-event catch rate on job 7's clock-health results"),
    ("job9_sim_50seeds_rescored", "bg_jobs.queue.job9_sim_50seeds_rescored",
     "Sim, same 50 seeds as job 1, rescored with the fixed score_faults()"),
    # 2026-12-31 (Job 6, CHESTER slow patterns) -- appended, not inserted,
    # same reasoning as the 2026-11-06 batch above. ESA-ADB's raw data/
    # folder is empty on this machine (gitignored, never committed,
    # re-downloaded here rather than assumed present) -- download must
    # run, and be verified, before job10 can read any channel series.
    ("download_esa_adb", "real_data_tests.esa_adb.download_esa_adb",
     "Re-download ESA-ADB Mission1/Mission2 (7.9GB, MD5-verified) -- data/ is empty on this machine"),
    ("job10_chester_slow_pattern", "bg_jobs.queue.job10_chester_slow_pattern",
     "CHESTER slow-pattern rerun, all 105 monitored ESA-ADB channels, both settings (Job 6)"),
    # 2027-01-01 (Job 7, ghost-excusal-awareness) -- appended, not inserted,
    # same reasoning as the 2026-11-06/2026-12-31 batches above.
    ("job11_ghost_excusal_50seeds", "bg_jobs.queue.job11_ghost_excusal_50seeds",
     "Sim, same 50 seeds as job1/job9, ghost-mode excusal-awareness fix wired in (Job 7)"),
    # 2027-01-01 (BUILD QUEUE ROUND 2, R2B) -- appended, not inserted,
    # same reasoning as every batch above.
    ("job12_boom_release_settled_50seeds", "bg_jobs.queue.job12_boom_release_settled_50seeds",
     "Sim, same 50 seeds as job1/job9/job11, boom-release settled check wired in (R2B)"),
    # 2027-01-01 (BUILD QUEUE ROUND 2, R3, sim-runs-chester) -- appended,
    # not inserted, same reasoning as every earlier batch above. Was cut
    # from master before R2B's job12 existed there, so job11 (not job12)
    # was the correct baseline this job's own write-up diffed against;
    # both jobs are independent reruns and neither depends on the other.
    ("job13_sim_runs_chester_50seeds", "bg_jobs.queue.job13_sim_runs_chester_50seeds",
     "Sim, same 50 seeds as job11, chester.tick() now wired in (R3)"),
]

PROOF_EXE_DEFAULT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..",
    "AI Stack C++ Test Build", "build", "proof_gracie_rulebook.exe",
)


def _load_status():
    # 2026-10-29: a disk-full crash truncated this file mid-write, and the
    # next run then crashed at startup on the empty file before reaching
    # any job -- treat anything unreadable as "nothing recorded yet"
    # instead, and say so, rather than taking the whole queue down again.
    if os.path.exists(STATUS_PATH):
        with open(STATUS_PATH) as f:
            raw = f.read()
        if raw.strip():
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                print(f"WARNING: {STATUS_PATH} is corrupted/unreadable -- starting from empty status.")
        else:
            print(f"WARNING: {STATUS_PATH} is empty -- starting from empty status.")
    return {}


def _save_status(status):
    # Atomic (write-then-replace) so a crash mid-write can never leave a
    # corrupted/empty status file -- the direct cause of the above.
    tmp_path = STATUS_PATH + ".tmp"
    with open(tmp_path, "w") as f:
        json.dump(status, f, indent=2, default=str)
    os.replace(tmp_path, STATUS_PATH)


def _save_status_safe(status):
    # 2026-10-29: this status save itself (not the job) is what actually
    # crashed the whole queue (disk-full, uncaught, outside any per-job
    # try/except) -- a save failure must never take down the rest of the
    # queue either, same isolation the module docstring already promises
    # for job failures.
    try:
        _save_status(status)
    except OSError as exc:
        print(f"WARNING: could not write {STATUS_PATH} ({exc!r}) -- continuing without saving status.")


def _now():
    return datetime.datetime.now().isoformat()


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    status = _load_status()
    print(f"=== Compute queue starting, {_now()} ===")

    for key, module_name, description in JOBS:
        if status.get(key, {}).get("outcome") == "SUCCESS":
            print(f"[{key}] already SUCCESS from a prior run -- skipping. ({description})")
            continue

        print(f"\n[{key}] STARTING, {_now()} -- {description}")
        status[key] = {"outcome": "RUNNING", "started_at": _now()}
        _save_status_safe(status)

        try:
            import importlib
            module = importlib.import_module(module_name)
            if key == "job5_cpp_proof_bigger":
                # job5's main() takes the proof executable path as argv[1]
                sys.argv = [module_name, PROOF_EXE_DEFAULT]
            module.main()
            status[key] = {"outcome": "SUCCESS", "started_at": status[key]["started_at"], "finished_at": _now()}
            print(f"[{key}] SUCCESS, {_now()}")
        except (Exception, SystemExit):
            tb = traceback.format_exc()
            status[key] = {
                "outcome": "FAILED", "started_at": status[key]["started_at"],
                "finished_at": _now(), "traceback": tb,
            }
            print(f"[{key}] FAILED, {_now()} -- logged, moving to the next job.\n{tb}")
        _save_status_safe(status)

    print(f"\n=== Compute queue finished, {_now()} ===")
    for key, _, _ in JOBS:
        print(f"  {key}: {status.get(key, {}).get('outcome', 'NEVER STARTED')}")


if __name__ == "__main__":
    main()
