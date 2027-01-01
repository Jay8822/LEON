# bg_jobs/queue/job11_ghost_excusal_50seeds.py
# Added 2027-01-01 -- Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""BUILD QUEUE FROM THE SAFETY CASE, Job 7 (ghost-excusal-awareness):
"50-seed rerun against bg_jobs/queue/out/job_fix_and_recover_50seeds.json.
Report how many disagreements remain and explain each kind left."

Same 50 seeds (201-250), same frozen rule book, same run_scenario() as
job_fix_and_recover_50seeds.py -- nothing in sim/ changed this round,
only agents/eden.py (renamed `_classify` -> public `classify_fault_class`,
zero behaviour change) and agents/ghost_mode.py (the actual fix: ghost
mode now calls that same real method before deciding whether a FAULT
needs escalating, instead of assuming every aggregate FAULT does).

Results go to bg_jobs/queue/out/job11_ghost_excusal_50seeds.json -- a
NEW file. job_fix_and_recover_50seeds.json is left untouched on purpose,
as the pre-fix baseline (the exact "190 disagreements" figure this job
is about) -- same "don't overwrite the thing you're comparing against"
discipline job_fix_and_recover_50seeds.py itself used against
job_eden_fault_clearing_50seeds.json.

Checkpointed per seed (resumable), same pattern as every other 50-seed
queue job -- this machine has crashed from memory pressure before.

Run from the repo root:
    python -m bg_jobs.queue.job11_ghost_excusal_50seeds
"""
import json
import os
import time

from sim.rulebook import build_rule_book
from sim.run_sim_test import run_scenario

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
OUT_PATH = os.path.join(OUT_DIR, "job11_ghost_excusal_50seeds.json")

SEEDS = list(range(201, 251))  # same 50 seeds as job1/job9/job_eden_fault_clearing/job_fix_and_recover


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    import sim.run_sim_test as rst
    print(f"Job 11 (build-queue Job 7): sim, same 50 seeds (201-250), ghost-excusal-awareness fix wired in. "
          f"sim module loaded from: {rst.__file__}")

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
