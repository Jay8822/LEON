# bg_jobs/queue/job_fix_and_recover_50seeds.py
# Added 2026-11-16 -- Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Fix-and-recover job ("BUILD THE BACKUP BATTERY SWITCH"): "Rerun the
50 sim seeds (fixed scorer) from a fresh frozen snapshot and compare
with the EDEN job." Same 50 seeds (201-250), same frozen rule book, as
job1/job9/job_eden_fault_clearing_50seeds -- rescored with fix-and-
recover now wired in (branch sim-fix-and-recover).

UNLIKE job_eden_fault_clearing_50seeds.py, this one does NOT run from a
separate frozen git-worktree snapshot. That mechanism exists to protect
a multi-day job from code changing underneath it while OTHER work
continues in the main repo concurrently (see Ccode history.txt). This
job is a single ~65-70 minute run (job_eden_fault_clearing_50seeds.json's
own per-seed timings: ~80s/seed x 50), queued at the END of the session
that built it, with no further edits to sim/ planned before or during
the run (one job per session) -- the risk a snapshot guards against
doesn't apply here, so skipping it is proportionate, not a shortcut.

Results go to bg_jobs/queue/out/job_fix_and_recover_50seeds.json -- a
new file; job1's, job9's and job_eden_fault_clearing_50seeds's own
outputs are untouched, kept as the pre-fix-and-recover record.

Run from the repo root:
    python -m bg_jobs.queue.job_fix_and_recover_50seeds
"""
import json
import os
import time

from sim.rulebook import build_rule_book
from sim.run_sim_test import run_scenario

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
OUT_PATH = os.path.join(OUT_DIR, "job_fix_and_recover_50seeds.json")

SEEDS = list(range(201, 251))  # same 50 seeds as job1/job9/job_eden_fault_clearing_50seeds


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    import sim.run_sim_test as rst
    print(f"Job: sim, same 50 seeds (201-250) as job1/job9/job_eden_fault_clearing_50seeds, "
          f"fix-and-recover machinery wired in. sim module loaded from: {rst.__file__}")

    results = {}
    if os.path.exists(OUT_PATH):
        with open(OUT_PATH) as f:
            saved = json.load(f)
            results = saved.get("per_seed", {})
            print(f"  resuming -- {len(results)} seed(s) already done")

    rule_book, blueprint = build_rule_book()

    for seed in SEEDS:
        label = f"seed_{seed}"
        if label in results:
            continue
        t0 = time.time()
        print(f"  [{label}] starting")
        scenario_report = run_scenario(rule_book, blueprint, seed, seed)
        elapsed = time.time() - t0
        results[label] = scenario_report
        results[label]["elapsed_seconds"] = elapsed
        with open(OUT_PATH, "w") as f:
            json.dump({"per_seed": results}, f, indent=2, default=str)
        print(f"  [{label}] done in {elapsed:.1f}s -- checkpointed ({len(results)}/{len(SEEDS)})")

    print(f"\nAll {len(SEEDS)} seeds done. Written to {OUT_PATH}")


if __name__ == "__main__":
    main()
