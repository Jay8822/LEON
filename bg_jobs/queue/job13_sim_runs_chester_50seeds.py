# bg_jobs/queue/job13_sim_runs_chester_50seeds.py
# Added 2027-01-01 -- Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""BUILD QUEUE ROUND 2, R3 (sim-runs-chester): "Wire [chester.tick()]
in, same settings as main.py (labelled sim values, no defaults).
Tests. Then a 50-seed rerun in the background, compared against
bg_jobs/queue/out/job11_ghost_excusal_50seeds.json."

Job 6 found sim/run_sim_test.py built a ChesterAgent in build_craft()
but never called chester.tick() anywhere in run_scored()'s per-sample
loop -- so CHESTER (and his Job 6 slow-pattern watch) never actually
ran in the sim, only in main.py's own demo loop. The fix is one line
in run_scored() (`craft["chester"].tick(second_offset)`, right after
gracie.process_readings()) -- nothing else in sim/ changed this round.

This branch (sim-runs-chester) is cut from master, BEFORE R2B's boom-
release settled-check landed on master -- so job11 (not job12) is the
correct, matching baseline to diff against, same sim/human_signoff.py
this branch still has. CHESTER has no authority (agents/chester.py's
own module docstring) and his consider_slow_pattern() hand-back is a
pure read of GRACIE's own already-latched state (agents/gracie.py,
point 15) -- so fault_detection, safe_state_time, and every ghost-mode
count should come out BYTE-IDENTICAL to job11. Only genuinely new
output is CHESTER's own slow_pattern_history/held_patterns, which
job11 never had at all (he never ticked).

Results go to bg_jobs/queue/out/job13_sim_runs_chester_50seeds.json --
a NEW file. job11_ghost_excusal_50seeds.json is left untouched on
purpose, as the baseline, same "don't overwrite the thing you're
comparing against" discipline every prior 50-seed job in this queue
has used.

Checkpointed per seed (resumable), same pattern as every other 50-seed
queue job -- this machine has crashed from memory pressure before.

Run from the repo root:
    python -m bg_jobs.queue.job13_sim_runs_chester_50seeds
"""
import json
import os
import time

from sim.rulebook import build_rule_book
from sim.run_sim_test import run_scenario

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
OUT_PATH = os.path.join(OUT_DIR, "job13_sim_runs_chester_50seeds.json")

SEEDS = list(range(201, 251))  # same 50 seeds as every prior 50-seed job in this queue


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    import sim.run_sim_test as rst
    print(f"Job 13 (BUILD QUEUE ROUND 2, R3): sim, same 50 seeds (201-250), chester.tick() now wired in. "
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
