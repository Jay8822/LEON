# Simulated LEON craft — results (Item 3, 27 October 2026 round)

**Every number on this page is SIMULATED** — a synthetic craft with
nine sensors, a blueprint and rule book co-designed together then
frozen (`sim/COMMISSIONING.md`), four faults and four kinds of normal
event planted by a separate script (`sim/fault_injection.py`) the
agents never read. Not real spacecraft data, not a validation of
anything. Per Jay's overriding condition for this round: **these
results are reported exactly as they came out, good and bad, with no
retry for a nicer-looking run.**

**Update, 28 October 2026**: real NASA battery aging data is now
available (`real_data_tests/nasa_liion_battery_aging/`,
`real_data_tests/nasa_randomized_battery/` — Jay added both
manually; the first was the exact dataset Item 3's own honest-limit
note below said was unreachable). The `dying_battery` fault below
still uses the SYNTHETIC decline curve described there — swapping in
the real `Capacity` trace is queued for a later round, with its own
commissioning and re-test, not done this round.

## What was built

`sim/blueprint.py` + `sim/rulebook.py` (co-designed, frozen together —
see `sim/COMMISSIONING.md` for the two real bugs found and fixed
before freezing, and the one finding investigated and deliberately
left as-is), `sim/craft.py` (clean timeline), `sim/fault_injection.py`
(separate, plants the four faults), `sim/real_data_sources.py`,
`sim/replay.py`, `sim/run_sim_test.py`. Nine sensors: battery_voltage,
battery_current, solar_current, engine_bay_temp, avionics_bay_temp,
thrust, fuel_flow, velocity, attitude_rate. One ~6-hour (21,600-sample,
1Hz) run.

### A real deviation from the approved plan: the NASA battery dataset

The approved plan called for battery_voltage/battery_current and the
dying-battery fault to be sourced from NASA's real Li-ion Battery
Aging Dataset. **That dataset could not be reached from this
machine** — its usual host (NASA DASHlink / c3.nasa.gov) timed out on
every attempt, data.nasa.gov's own catalog page has no working direct
file link, and the known mirrors (IEEE DataPort, Kaggle) both require
creating an account, which this project avoids doing without asking
first. This is a genuine access obstacle hit while building, not a
shortcut — reported here plainly. battery_voltage/battery_current and
the dying-battery fault use an honestly-labelled SYNTHETIC model
instead, same discipline already used for thrust/fuel_flow (which
never had a real analogue). Jay should decide whether this is worth
chasing further. See `sim/real_data_sources.py`'s module docstring for
the full account of what was tried.

Real-data grounding that DID work as planned: solar_current,
engine_bay_temp, avionics_bay_temp, velocity and attitude_rate all
bootstrap real sample-to-sample noise character from OPS-SAT's two
validated 1Hz channels (CADC0872, CADC0894) — noise character, not a
physical analogy (see that module's docstring for exactly which pairs
and why).

### Commissioning

Two real design bugs found and fixed before the blueprint/rule book
were frozen (commit `d23c8af`): the derivation-chunk length didn't
match the scored run's length (a random walk's spread grows with
√time, so every channel drifted past its line within hours); the
expected-cause window only covered a kick's ramp, not its decay tail,
latching FAULT permanently with nothing to ever release it in this
one continuous run. A third finding (two unaffected channels show a
handful of false FAULT samples very late in the clean run) was
investigated and deliberately left as-is — an accepted, inherent
consequence of a 95th-percentile threshold on one full-length run,
not a defect. Full detail: `sim/COMMISSIONING.md`.

## Scoring: both runs, side by side

Per Jay's approved change 2: the exact same seed, faults and frozen
rule book, run TWICE — once with GRACIE given no help from the
craft's own plan (`expected_causes` always empty), once with her real
event schedule fed in.

### Fault detection

| Fault | Channel | Without plan | With plan |
|---|---|---|---|
| dying_battery | battery_voltage | FAULT, delay 434s | FAULT, delay 434s (unchanged — no event overlaps this fault's window) |
| stuck_sensor | attitude_rate | **MISSED** | **MISSED** |
| noisy_sensor | fuel_flow | FAULT, delay 447s | FAULT, delay 447s (unchanged) |
| bad_engine_burn | battery_current | FAULT, delay 0s | **WARNING only**, delay 72s |

**stuck_sensor is never detected, in either run — exactly the finding
Jay asked to see reported plainly (approved change 4).** A frozen
sensor produces no crossing and no jump, by construction; it is
invisible to all three of GRACIE's current senses. This is not a bug
and was not patched — it's the precise, concrete reason the Diagnostic
checklist (SPEC.md, not built yet) exists.

**bad_engine_burn is the other approved-change-4 finding, and it's a
genuinely nuanced one.** Without the plan, the wrong-sized burn's
battery_current channel crosses its line and is flagged FAULT
immediately — looks "caught." WITH the plan, that same crossing gets
**demoted to WARNING**, because GRACIE's `expected_causes` only ever
says "a cause was commanded here," not "and here is the correct
size" — she cannot tell a correctly-sized burn from an underpowered
one. Knowing the plan made this fault look LESS urgent, not more. This
is not a flaw in the scoring; it's a direct demonstration of exactly
the gap the Diagnostic checklist is meant to close (checklist item 2,
"did the related sensors move too," and item 1, "what happened just
before" — neither checks WHETHER the move was the right size).

### False alarms on normal events (22 opportunities: 8 events × their affected channels)

| | Without plan | With plan |
|---|---|---|
| Events false-alarmed | 22 / 22 | 2 / 22 |

Without the plan, every single normal event (burns, corrections,
battery switches, occlusions) is flagged FAULT — expected, since
nothing tells GRACIE these are explained. With the plan, this drops to
2 — **both of them battery_switch's own battery_voltage reading**,
and both turn out to be a masking effect, not a new false alarm (see
below). **The plan's value here is real and large: it suppresses
20 of 22 false alarms this run would otherwise raise**, at the cost
of the bad_engine_burn demotion above.

### A recurring finding: the exact masking pattern already found in real ESA-ADB data (A76) shows up again, in this synthetic sim

The two remaining "false alarms" (`battery_switch_1`/`_2` on
battery_voltage) are not actually caused by the battery switch event
at all. battery_voltage latches FAULT at sample 434 (the dying-battery
fault, which starts at sample 400) and **never clears** — there is no
`clear_fault()` call anywhere in this one continuous run. By the time
either battery_switch event happens (samples 5200 and 15800), the
channel has already been sitting latched FAULT for roughly 4,800 and
15,400 samples respectively, for a completely different reason. The
battery switch's own jitter is invisible behind that pre-existing
latch — **structurally identical** to `ASSUMPTIONS.md` A76 and
`real_data_tests/esa_adb/CHECKS.md` 2b's real finding: a channel
already falsely (or, here, genuinely) latched can hide whether a
later, different event would have been caught on its own merits. Not
designed in on purpose — found by actually checking why these two
events still showed up, not assumed to be a leftover rounding error.

### Background false alarms (outside any known event or fault window)

| Channel | Without plan | With plan |
|---|---|---|
| battery_voltage | 18,440 samples (from sample 3,100) | 18,440 samples (unchanged — same dying_battery latch, outside its own 400–3,100 window) |
| battery_current | 19,160 samples (from 1,740) | 0 |
| solar_current | 14,000 samples (from 7,300) | 0 |
| engine_bay_temp | 19,220 samples (from 1,740) | 1,360 samples (from 20,240) |
| thrust | 19,220 samples (from 1,740) | 0 |
| velocity | 19,220 samples (from 1,740) | 0 |
| fuel_flow | 6,800 samples (from 14,800) | 6,800 samples (unchanged — the noisy_sensor fault's own latch, outside its own 13,000–14,800 window) |

**Without the plan, five of nine channels spend most of the run
permanently latched FAULT from their very first normal event onward**
— every kick-affected channel's first burn or correction, once it
crosses its line unexplained, never comes back, because this
continuous sim has no reset point (unlike the real-data tests' daily
`clear_fault()`). With the plan, this drops to one lingering case:
engine_bay_temp latches at sample 20,240 — exactly the sample
immediately after `bad_engine_burn`'s own covered window closes
(20,000–20,240). Investigated, not fully run down under this round's
time: most likely the kick's decay leaves a fractional residual right
at that boundary. Reported as-is rather than quietly patched.

battery_voltage and fuel_flow's unchanged background counts are the
SAME masking pattern as above, just outside any event window instead
of during one: once latched, nothing in this run clears them,
regardless of the plan.

### EDEN / orchestrator / CHESTER / ghost mode

EDEN enters SAFE_MODE for 20,766 of 21,600 samples — **identical in
both runs.** This is the aggregate-masking consequence of the same
no-reset structure: `GracieAgent.health_state` is a worst-case rollup
across all nine channels, and dying_battery's permanent latch (from
sample 434 onward) alone keeps the aggregate at FAULT for almost the
entire run regardless of what the plan does for every other channel.
Knowing the plan measurably helps individual channels (see above) but
is invisible at the aggregate, system-wide level this run — EDEN's
real reaction is dominated by the single worst, earliest, never-
cleared fault. GhostModeHarness logged 20,766 comparisons in each run
with **zero disagreements** — the orchestrator's `decide()` always
agreed with EDEN's real SAFE_MODE reaction here, which is expected:
ghost mode's own documented scope sends every GRACIE FAULT straight
to `decide()` with `Severity.VIOLATED` (no independent second check
exists yet), so agreement was never really in doubt — not a
meaningful validation of ghost mode so much as a predictable
consequence of its own known, named gap (see `agents/ghost_mode.py`'s
module docstring, point 1).

CHESTER ran throughout (watching every `chester/watch` announcement);
no dedicated CHESTER-specific scoring was done this round — out of
scope for detection/false-alarm/delay scoring, which is what was
approved.

### ETHAN and LUNAE

Ran exactly as they currently are — their existing simple mode/nav-
state reporting only. **Neither was upgraded to consume this sim's
actual thrust/fuel_flow/velocity/attitude_rate values in any detailed
way.** This is a real, known gap, not glossed over: this sim currently
tells us nothing about ETHAN's or LUNAE's own health-monitoring
capability, because neither has one yet beyond their existing simple
status fields.

## What wasn't done (explicitly deferred, not forgotten)

- **Isolation scoring.** The Diagnostic checklist (SPEC.md, Step 2 of
  the prior round) isn't built yet — there is nothing to score
  isolation against. Both the stuck-sensor miss and the bad-burn
  demotion above are exactly the cases that checklist is meant to
  address; this sim makes the gap concrete rather than closing it.
- The one remaining background false alarm on engine_bay_temp (right
  at `bad_engine_burn`'s window boundary) is reported, not root-
  caused in full.
- ETHAN/LUNAE real health-monitoring, as above.
- A richer multi-seed run (this round is one fixed seed, as approved
  then) — see the Item 3b round below, which does exactly this.

---

# Item 3b re-test (27 October 2026) — three design changes, re-run on
# the same seed AND three fresh seeds with new fault timings

Three changes to GRACIE's core, driven directly by this page's own
first-round findings above (full design: `Ccode update.txt`, "ITEM
3b"; code: `agents/gracie.py`/`agents/gracie_rulebook.py`, commit
`152a876`): expected causes now carry a real expected SIZE, not just
"a cause was commanded"; a new crossing on an already-latched channel
now reaches the orchestrator (`agents/escalation_watch.py`, a labelled
STAND-IN); a new, fourth sense, **Stillness**, flags a channel whose
variation stays below the blueprint's stated minimum.

Also added this round: `sim/human_signoff.py` (Jay's approved change
6) — a simulated human who releases a channel's latch once it's run
past a response delay and isn't currently inside a real, live fault,
driving `EscalationOrchestrator`'s actual sign-off state machine
rather than bypassing it. Second commissioning round (`sim/
COMMISSIONING.md`) found and fixed two more real design bugs before
re-freezing (`f57bbd9`) — full detail there; short version: Stillness's
own derivation didn't match how its real check actually runs, and
`solar_current` needed `allow_steady=True` (it's this sim's own
version of SPEC.md's "light sensors in Earth's shadow" example).

**Per Jay's instruction, this is a genuine re-test, not a repeat**:
the same seed as the first round, for a direct before/after on the
exact same faults, AND three fresh seeds (scenario noise AND fault
timing both re-randomized, `sim/fault_injection.py`'s new
`timing_seed` parameter) never seen before freezing anything. All
four results below, good and bad, exactly as they came out.

## Did the three fixes actually fix what they were built for?

| Finding this was meant to fix | Result, all 4 seeds |
|---|---|
| `stuck_sensor` invisible to all three original senses | **Fixed, and it generalises.** Caught by Stillness in EVERY seed (FAULT, delay 93–108s) — the clearest, most robust result in this round. |
| `bad_engine_burn` demoted FAULT→WARNING by a size-blind expected cause | **Did not actually test what we thought.** See below — it turns out this fault's own detection was never level-driven to begin with. |
| `new_crossing_while_latched` only logged, not escalated | **Built and proven to escalate** (`agents/escalation_watch_test.py`), but this sim doesn't independently confirm it changes anything observable at the aggregate level — see EDEN/aggregate section below. |

### `bad_engine_burn`: the demotion story from the first round doesn't hold up — checked, not assumed

In every one of the four seeds, `bad_engine_burn` is detected as
**WARNING, not FAULT**, at a delay of 72–77 seconds — **identical
between the without- and with-expected-causes runs, every time.**
Checked directly, not inferred: `battery_current`'s value never once
crosses its own LEVEL line anywhere in the fault's window, in any
seed (confirmed by direct inspection of the injected series) — the
WRONG_BURN_SCALE=0.25 kick is simply too small to reach LEVEL at all.
What actually fires is **LEASH**: the kick's sustained rate of change
clears `leash_slope_limit` for long enough to reach the soft duration
(~72–77s in), which GRACIE's leash sense has never consulted
`expected_causes` for, in any round. The first round's "FAULT without
the plan → WARNING with it" was a real, observed number, but — now
that `sim/human_signoff.py` stops channels from staying permanently
latched from unrelated earlier events — it's clear that difference
came from which *pre-existing* latch state each run happened to carry
into the fault's window, not from this fault's own crossing being
excused differently. **The expected-cause size fix is still real and
necessary** — the commissioning check above caught it correctly
excluding a wrong-sized kick from a completely different event
(`course_correction_2`/`thrust`) — it simply isn't the mechanism that
explains `bad_engine_burn` specifically. Reported plainly as a
correction to the first round's own story, not glossed over.

### `noisy_sensor`: generalises badly — caught in the original placement, missed in all three fresh ones

| Seed | Detected? |
|---|---|
| same_seed (original placement) | FAULT, delay 447s |
| fresh_seed_1 | **MISSED** |
| fresh_seed_2 | **MISSED** |
| fresh_seed_3 | **MISSED** |

Checked why, not just noted it: `fuel_flow`'s LEVEL line was never
crossed in any fresh-seed placement (confirmed by direct inspection —
e.g. fresh_seed_1's actual values stayed within
[0.168, 0.186] against bounds of [0.123, 0.258]). The fault's extra
jitter is a FIXED width; whether it's enough to reach LEVEL depends on
where `fuel_flow`'s own unbounded random-walk baseline happens to sit
at the moment the fault lands — which is exactly what re-randomizing
the timing was for, and exactly the kind of fragility it was supposed
to surface. **A second, separate finding underneath this one**:
`fuel_flow` was NOT actually blind to the fault in the fresh seeds —
its JUMP sense fired on 1,447 of the fault's 1,800 samples in
fresh_seed_1 (checked directly). `score_faults()` only ever looks at
LATCHED severity (level/leash/Stillness), so a fault that only ever
shows up as repeated jump events scores as "missed" even though
GRACIE's aggregate `health_state` would show WARNING almost
continuously throughout. This is a scoring-definition gap, not the
same kind of structural blind spot `stuck_sensor` has — worth fixing
in a later round's scoring (count jump-only coverage separately), not
something to quietly patch into this round's numbers now.

## False alarms on normal events (22 opportunities, every seed)

| Seed | Without the plan | With the plan |
|---|---|---|
| same_seed | 13/22 | 2/22 |
| fresh_seed_1 | 13/22 | **4/22** |
| fresh_seed_2 | 13/22 | 2/22 |
| fresh_seed_3 | 12/22 | 2/22 |

The "without" column is fairly stable across seeds (12–13/22) — most
normal events get falsely flagged without the plan, regardless of
timing, as expected. The "with" column mostly matches the first
round's 2/22, except fresh_seed_1 (4/22) — its own commissioning check
(below) already showed 2 false alarms on the clean, fault-free
timeline for this exact seed, so at least some of this seed's extra
false alarms are the same already-accepted statistical phenomenon
landing on a different noise draw, not a new defect. Without the
plan's 22/22 from the very first round (before `sim/human_signoff.py`
existed) is not directly comparable to this round's 12–13/22 — this
round's human sign-off periodically releases channels that would
previously have stayed permanently latched from an earlier,
unrelated event, so fewer events inherit a stale pre-existing latch.

## Commissioning check, repeated on every seed (frozen blueprint/rule book — reported, never corrected)

| Seed | False alarms on the clean, fault-free timeline |
|---|---|
| same_seed | 0/22 |
| fresh_seed_1 | **2/22** |
| fresh_seed_2 | 0/22 |
| fresh_seed_3 | 0/22 |

fresh_seed_1's clean timeline shows 2 false alarms that the frozen
blueprint/rule book cannot be adjusted to fix this round (Jay's
commissioning guardrail: corrections only happen before the freeze
commit). Same accepted phenomenon as the first round's own
"investigated, not corrected" finding — a percentile-derived
threshold has a non-zero false-alarm rate by construction, and a
fresh seed is simply one more draw from that same distribution,
landing slightly worse for this specific noise realisation.

## EDEN's aggregate reaction: still dominated by SOME channel, every time, in every seed

| Seed | Without the plan | With the plan |
|---|---|---|
| same_seed | 20,745/21,600 | 20,741/21,600 |
| fresh_seed_1 | 19,170/21,600 | 18,545/21,600 |
| fresh_seed_2 | 20,332/21,600 | 20,329/21,600 |
| fresh_seed_3 | 19,859/21,600 | 19,232/21,600 |

`sim/human_signoff.py` genuinely works at the PER-CHANNEL level (the
background-false-alarm channel lists visibly shrink between without/
with, and individual latches now provably clear — confirmed by
`clear_fault` calls actually firing). But `GracieAgent.health_state`
is a worst-case rollup across all nine channels, and with nine
channels each carrying some non-zero false-alarm rate, the odds that
EVERY one of them is simultaneously clear at any given instant stay
low — so EDEN's own aggregate SAFE_MODE reaction barely moves, in
every seed, with or without the plan. GhostModeHarness logged zero
disagreements in every seed, every run — expected, given its
documented narrow scope (same reasoning as the first round), not a
meaningful validation on its own.

## What this round adds to "what wasn't done"

- Scoring doesn't currently count jump-only (non-latching) coverage
  separately from latched-severity detection — `noisy_sensor`'s
  fresh-seed misses above are a concrete case where this matters.
- `agents/escalation_watch.py`'s forwarding isn't independently
  scored in this sim (no second rule set to disagree with it, same
  gap `GhostModeHarness` already has) — built and unit-tested, but
  this run doesn't demonstrate it changing a craft-level outcome.
- A variant where the simulated human sometimes answers wrong (Jay's
  own note for later, not this round).
- Isolation scoring, still deferred, same reason as the first round.

# Item C: EDEN's fault-class-aware reaction (28 October 2026)

Three changes, driven by this page's own ~90% SAFE_MODE finding:
GRACIE's rule book now states a fault class (major/non-urgent/boom)
per sense per sensor; her report now says which sense is currently
responsible for a channel's severity (`causing_sense`); EDEN looks
that up against her own copy of the SAME table and reacts NON_URGENT
-> flagged and logged only, MAJOR -> HOLD (not SAFE_MODE), BOOM ->
SAFE_MODE with the mandatory human sign-off. Code: `agents/gracie.py`/
`agents/gracie_rulebook.py`/`agents/eden.py` (commit `8eef826`); sim
wiring and third commissioning round (commit `4fe727c`) found no
blueprint/rule-book regressions. Re-tested on the same 5 seeds (the
original 4 plus a brand-new `fresh_seed_4`), both expected-cause
modes, same discipline as every round: reported exactly as it came
out.

## Fault detection: completely unchanged, as it should be

Every fault's detection timing (noticed/flagged, per sense, per seed)
is IDENTICAL to the pre-Item-C re-score above, in all 5 seeds, both
modes. Expected, and confirmed rather than assumed: Item C never
touches level/jump/leash/Stillness's own logic, only what happens
AFTER a severity is already decided -- this is the correctness check
that Item C didn't quietly change detection while fixing reaction.

## The root-cause fix works: SAFE_MODE time drops dramatically, replaced by HOLD

| Seed | Mode | HOLD (of 21,600s) | SAFE_MODE | MONITORING (nominal) | MONITORING (non-urgent, flagged) |
|---|---|---|---|---|---|
| same_seed | without plan | 19,005 (88%) | 1,800 (8%) | 795 | 0 |
| same_seed | with plan | 19,738 (91%) | 1,081 (5%) | 781 | 0 |
| fresh_seed_1 | without plan | 17,500 (81%) | 1,800 (8%) | 2,300 | 0 |
| fresh_seed_1 | with plan | 17,839 (83%) | 1,072 (5%) | 2,689 | 0 |
| fresh_seed_2 | without plan | 18,626 (86%) | 1,800 (8%) | 1,174 | 0 |
| fresh_seed_2 | with plan | 19,369 (90%) | 1,068 (5%) | 1,163 | 0 |
| fresh_seed_3 | without plan | 18,112 (84%) | 1,800 (8%) | 1,688 | 0 |
| fresh_seed_3 | with plan | 18,512 (86%) | 2,009 (9%) | 2,009 | 0 |
| fresh_seed_4 | without plan | 18,624 (86%) | 2,400 (11%) | 576 | 0 |
| fresh_seed_4 | with plan | 13,311 (62%) | **7,728 (36%)** | 561 | 0 |

The first round's own finding (EDEN in SAFE_MODE for ~90-96% of every
run) is gone -- what was SAFE_MODE time is now correctly split, the
large majority landing in HOLD (a real, distinct, less drastic
reaction) and only a genuine boom-classed condition reaching
SAFE_MODE. This is the fix working as intended.

**MONITORING (non-urgent, flagged) is zero in every single cell,
every seed, every mode.** Investigated, not assumed: `_classify()`
takes the WORST class among every channel currently at WARNING or
FAULT in the whole report, and with 9 channels each carrying some
nonzero false-alarm or fault rate, there is essentially always SOME
channel at MAJOR or BOOM somewhere on the craft once the run is more
than a few minutes old -- so a genuinely non-urgent-only state (every
non-nominal channel being jump/leash-soft and nothing else) never
actually occurs in this sim. Same aggregate-masking shape as the
first re-test round's EDEN finding, now showing up in the fault-class
split too, not fixed by this change and not expected to be -- it's a
property of having many independently-faulting channels, not a flaw
in the classification itself.

## A real finding, caught by checking the data, not assumed: SAFE_MODE time is inflated by an already-EXCUSED warning

`engine_bay_temp`'s LEVEL class is BOOM (Jay's correction). Checked
directly why `fresh_seed_4`'s SAFE_MODE time jumps to 7,728s (with the
plan) against ~1,070-1,080s for every other seed: `engine_bay_temp`
itself only has ONE real FAULT episode (600 samples, 18,873-19,473 --
the same human-signoff-release pattern as elsewhere). The REST of the
SAFE_MODE time, in every seed, comes from something the plan was
supposed to have already handled -- at sample 1,527 of `same_seed`'s
with-plan run, `engine_bay_temp` shows `severity=WARNING`,
`level_active=True`. That combination is only reachable through
`_process_level`'s MATCHED-expected-cause branch (the non-matched
path always sets FAULT, never WARNING) -- confirmed by reading the
code, not inferred -- which means this is an engine burn's or course
correction's EXPECTED kick, correctly logged by GRACIE as WARNING,
not flagged, exactly as designed. **But `EdenAgent._classify()` reacts
to ANY WARNING-or-FAULT severity, regardless of why it's WARNING** --
it has no way to tell "logged because genuinely non-urgent" apart from
"logged because an expected cause already excused it." Since
`engine_bay_temp`'s LEVEL sense is BOOM-classed, every one of its four
expected kicks this round still drives EDEN to SAFE_MODE, even though
GRACIE already correctly decided nothing was wrong. `fresh_seed_4`'s
much larger number is this SAME mechanism plus an unusually long
background false WARNING/FAULT episode on `engine_bay_temp` for that
seed's own noise draw (consistent with the project's own established
"one more draw from the false-alarm distribution" explanation used
throughout this sim and the real ESA-ADB/OPS-SAT work) -- the excused-
kick contribution alone, visible in the other four seeds, is roughly
constant (~1,070-1,080s); fresh_seed_4 adds a much larger, separate
background episode on top of it.

**Not fixed this round, on purpose** -- the frozen blueprint, rule
book and EDEN logic don't change after seeing a faulted result, same
discipline as every round. This is reported here as a genuine gap for
a future round to close (candidates, not decided: restrict EDEN's
classification to FAULT-severity reports only; or have GRACIE's
report distinguish "excused" from "genuinely non-urgent" explicitly,
since both currently present as a plain WARNING with a
`causing_sense`). Flagged plainly because an already-excused,
correctly-logged kick driving the WHOLE CRAFT into SAFE_MODE is
exactly the kind of consequence a boom classification should not have
-- a real, concrete argument for fixing this before this mechanism is
trusted for anything beyond a proof of concept.

## What this round adds to "what wasn't done"

- The EDEN classification gap above (reacts to excused WARNINGs, not
  just genuinely unexplained ones) -- a real, found, unfixed gap.
- EDEN's own tighter-tolerance validation (SPEC.md: "against the
  agent's rules AND her own") -- deliberately its own future round,
  not bundled in or skipped.
- `agents/lunae.py`'s independent "any FAULT -> HOLD" reaction
  (process_telemetry, separate from EDEN's new command) -- doesn't
  affect this sim (never wired to it), but is a real, separate
  inconsistency in the wider system, unexamined further this round.

# Re-score: "noticed" vs "flagged", per sense (27 October 2026,
# Jay's ordered re-score, item A — done before Item 4)

The gap above (`noisy_sensor` scoring as flat-out "missed" even
though its JUMP sense fired on most of the fault's samples) is a
scoring-DEFINITION gap, not a GRACIE gap — fixed here by scoring two
genuinely different questions, per sense and combined, for every
planted fault, matching `real_data_tests/esa_adb/`'s own
caught_logged/caught_flagged convention extended to GRACIE's now-four
senses:
- **noticed (logged):** did GRACIE raise ANY activity for this
  sense — a level crossing, a jump event, leash reaching soft, or
  Stillness — during the fault's window? Jump counts here even though
  it never changes `severity` at all.
- **flagged (latched):** did that sense actually latch `severity` to
  FAULT (leash's hard duration, for leash)?

Blueprint/rule book stayed frozen throughout — this is a re-score of
the SAME saved behaviour, not a re-run with anything changed.

## Every planted fault, every seed: noticed is fast, flagged is a much higher bar

| Seed | Fault | Combined noticed (delay, s) | Combined flagged (delay, s) | Senses that noticed | Senses that flagged |
|---|---|---|---|---|---|
| same_seed | dying_battery | 9 | 434 | level, jump | level |
| same_seed | stuck_sensor | 100 | 100 | jump, stillness | stillness |
| same_seed | noisy_sensor | 1 | 447 | level, jump | level |
| same_seed | bad_engine_burn | 5 | **never** | jump, leash | — |
| fresh_seed_1 | dying_battery | 6 | 670 | level, jump | level |
| fresh_seed_1 | stuck_sensor | 108 | 108 | jump, stillness | stillness |
| fresh_seed_1 | noisy_sensor | 1 | **never** | jump | — |
| fresh_seed_1 | bad_engine_burn | 4 | **never** | jump, leash | — |
| fresh_seed_2 | dying_battery | 7 | 644 | level, jump | level |
| fresh_seed_2 | stuck_sensor | 93 | 93 | level, jump, stillness | level, stillness |
| fresh_seed_2 | noisy_sensor | 1 | **never** | jump | — |
| fresh_seed_2 | bad_engine_burn | 1 | **never** | jump, leash | — |
| fresh_seed_3 | dying_battery | 1 | 476 | level, jump | level |
| fresh_seed_3 | stuck_sensor | 106 | 106 | jump, stillness | stillness |
| fresh_seed_3 | noisy_sensor | 0 | **never** | jump | — |
| fresh_seed_3 | bad_engine_burn | 1 | **never** | jump, leash | — |

(`with_expected_causes` is identical to `without` in every cell above
— none of these four faults' own detection timing changes with the
plan, same finding as the first re-test round, now confirmed at the
per-sense level too.)

**The headline, not previously visible under flagged-only scoring:
every single fault, in every seed, is NOTICED within 0–9 seconds —
almost always via JUMP, which fires on the very first large sample-to-
sample discontinuity the fault creates.** "Flagged" is a dramatically
higher, slower bar: `dying_battery` takes 434–670s to actually latch;
`stuck_sensor` and `bad_engine_burn` either flag quickly via a
different mechanism (Stillness, not level/jump) or never flag at all.
`noisy_sensor` and `bad_engine_burn` NEVER flag in ANY seed —
`noisy_sensor` only ever shows up as noticed (jump), never latched;
`bad_engine_burn` reaches leash's SOFT edge (noticed) but never HARD
(flagged), confirming the first re-test round's own correction (this
fault is leash-driven, not level-driven, and `expected_causes`
genuinely doesn't touch leash at all). **This is a real, concrete
argument for CHESTER-level escalation of sustained "noticed, never
flagged" conditions** — not built or scored this round, noted as a
real candidate for later, not acted on now.

## False alarms on normal events: when flagged, it's always LEVEL — never leash, jump or Stillness

| Seed | Mode | Flagged | Noticed-only (never flagged) |
|---|---|---|---|
| same_seed | without plan | 13/22, all LEVEL | 5/22 |
| same_seed | with plan | 2/22, all LEVEL | 16/22 |
| fresh_seed_1 | without plan | 13/22, all LEVEL | 6/22 |
| fresh_seed_1 | with plan | 4/22, all LEVEL | 15/22 |
| fresh_seed_2 | without plan | 13/22, all LEVEL | 5/22 |
| fresh_seed_2 | with plan | 2/22, all LEVEL | 16/22 |
| fresh_seed_3 | without plan | 12/22, all LEVEL | 6/22 |
| fresh_seed_3 | with plan | 2/22, all LEVEL | 16/22 |

Every false alarm that ever reaches FLAGGED, in every seed, every
mode, is LEVEL-driven — not one is leash, jump or Stillness. This
matches design expectations (a normal event's expected kick is sized
to plausibly cross LEVEL if unexplained, not to cross leash's slope
limit or trip Stillness) rather than revealing anything new. The
`expected_causes` plan's real effect, visible clearly here: it mostly
converts a LEVEL false-FLAG into a LEVEL false-NOTICE (logged, not
latched) — noticed-only count roughly triples (5–6 -> 15–16) exactly
as flagged drops, consistent with the design intent, not a side
effect.

## What this adds to "what wasn't done"

- The CHESTER-level "noticed, never flagged, for a long time"
  escalation idea above — real, surfaced by this re-score, not built.

# Rescore with the fixed scorer (9 November 2026 round)

`score_faults()` used to credit a catch anywhere from a fault's own
start to the end of the entire run, with no upper bound — fixed
(commit `0fa0a92`, see Ccode update.txt, "SMALL BUILD NOW") to
only count inside the fault's own window plus a grace period (120s,
Stillness's own window, reused not invented), and to give no credit
if the channel was already latched FAULT when the fault started. Same
50 seeds (201-250) as the original job 1 batch, same frozen rule
book, rescored from a fresh snapshot (job 9,
`bg_jobs/queue/job9_sim_50seeds_rescored.json`) — job 1's own numbers
below are kept exactly as they were, marked superseded, not deleted.

## Per-fault catch rate, old scorer vs fixed scorer, all 50 seeds

| Fault | Old (unbounded) | Fixed | What changed |
|---|---|---|---|
| dying_battery | 50/50 | 50/50 | unchanged — every catch was always genuinely inside its own window |
| stuck_sensor | 50/50 | 49/50 | 1 drop — masking, see below |
| noisy_sensor | 18/50 | 1/50 | 17 were spurious — credited later, unrelated activity on the same channel, not this fault |
| bad_engine_burn | 15/50 | 11/50 | 4 were spurious, same reason |

**The old scorer badly overstated noisy_sensor specifically — not a
small correction.** 17 of its 18 old "catches" were the unbounded
window crediting something that happened later in the run, on
`fuel_flow`, for a reason that had nothing to do with the planted
fault (the exact mechanism first found and fixed via seed_201 — see
Ccode update.txt). The real catch rate for this fault is 1/50 (2%),
not 36% — a materially different, and much more honest, number.

**The one stuck_sensor drop (seed_248) is a real masking case, not a
scorer quirk — checked directly.** `attitude_rate` (stuck_sensor's own
channel) has its own background false alarm starting at sample 12685;
the planted stuck_sensor fault doesn't start until sample 13132 — the
channel is already latched FAULT, from an unrelated cause, the moment
the real fault begins. No credit given, correctly: this is the same
A76 masking phenomenon already confirmed in real ESA-ADB data, now
also seen in the synthetic sim.

**Grace made no difference, checked exactly, not assumed.** Every
seed's `fault_detection` and `fault_detection_grace_zero` (grace=0)
entries are identical, per fault, across all 50 seeds — mean 2.22,
stdev 0.46, min 1, max 3 faults flagged per seed, both ways. Every
genuine catch in this batch happened well inside its own fault
window; the 120s grace never once was the difference between a catch
and a miss here. Worth knowing before trusting the grace constant did
anything this round — it didn't need to.

## False alarms and HOLD time: unchanged, and they should be

Every false-alarm count and every `safe_state_time` figure (HOLD,
SAFE_MODE, MONITORING_NOMINAL, both modes) is identical between job 1
and job 9, down to the exact mean/stdev/min/max. This is expected, not
a gap in the fix: the scorer only changes how a catch is CREDITED
after the run finishes — it has no effect on GRACIE/EDEN's own live
behaviour during the run, which is still exactly what it was. The
reason false alarms and HOLD time stay elevated either way is
unrelated to this fix: latch release (standard release / EDEN
excused-vs-genuine) isn't built yet, so a background false alarm
still holds a channel (and the craft) for a long time regardless of
how the catch is scored afterward.

## What this adds to "what wasn't done"

- EDEN excused-vs-genuine and latch/standard release are still not
  built — this round only fixed how catches are scored, not anything
  about how long a false alarm is allowed to hold a channel.

---

# EDEN fault-clearing: expected-boom confirmation + standard/boom release (9 November 2026)

Two mechanisms, built together on branch `eden-fault-clearing`, both
exercised against the same frozen rule book and the same 50 seeds
(201-250) as job 9, rescored from a fresh snapshot
(`bg_jobs/queue/job_eden_fault_clearing_50seeds.py`, job output
`bg_jobs/queue/out/job_eden_fault_clearing_50seeds.json`):

- **Expected-boom confirmation**: a correctly-excused reading on a
  boom-classed channel no longer gets a free pass from GRACIE's
  pattern match alone — EDEN now asks the cause's owning agent (from
  the blueprint) to confirm it's genuinely happening, and only stays
  quiet once confirmed.
- **Standard release**: a non-boom fault that's settled back to
  normal and stayed there for a settle time now actually gets
  released by its own agent, instead of staying latched for the rest
  of the run.

Job 9 predates both — no release mechanism existed at all, for
anything, boom or not.

## SAFE_MODE time: down in every single seed, exactly where it should be

`with_expected_causes` is the only scenario where boom-channel
excusal can fire (it needs an active expected cause to excuse
against). There, SAFE_MODE time dropped in **50/50 seeds, zero
exceptions**:

| | job 9 (mean/seed) | eden job (mean/seed) | change |
|---|---|---|---|
| SAFE_MODE | 3589s | 3214s | -10.4% |
| HOLD | 16471s | 16849s | +2.3% |

The drop moves almost entirely into HOLD, not down to nominal —
correct: when a confirmed boom channel goes quiet, the craft only
drops all the way out of a safe state if nothing else is also
genuinely abnormal at that moment; often something else (non-boom)
still is, so HOLD rather than MONITORING_NOMINAL picks up the
difference.

**Not a confirmation shortcut letting anything real through, checked
not assumed.** Every boom-channel excusal this round — 18,757
`asked` log entries across all 50 seeds — was confirmed against
ground truth: 18,413 by ETHAN (engine burns), 344 by LUNAE (course
corrections). Zero `raised_no_owner`, zero `raised_timeout` anywhere
in the batch. This sim's two active expected-cause kinds both have a
real owner in the blueprint, so the "unknown owner" and "timeout
with no confirmation" raise paths exist and are proven by unit test,
but didn't have occasion to fire in this particular 50-seed batch —
worth knowing before assuming they've been exercised against the
real scenario, not just synthetically.

`without_expected_causes` (the control — no expected causes active,
so nothing to excuse) is correctly untouched: SAFE_MODE/HOLD means
move by under 0.1% (16733s→16744s HOLD mean, noise-level — see
below), and `engine_bay_temp`'s own background-false-alarm sample
count is **exactly** 143999 in both job 9 and the eden job, in every
scenario where it appears — the boom channel's behaviour is
bit-for-bit unchanged outside the one mechanism meant to change it.

## Standard release fixes a masking case already named in this file

`agents/gracie.py`'s A76 masking pattern — a channel already latched
FAULT from an unrelated cause the moment a real fault starts, so the
real fault gets no credit — was found in seed_248 two rounds ago (see
"Rescore with the fixed scorer" above) and left as a known, unfixed
gap. Checked directly this round, not assumed: in seed_248,
`attitude_rate`'s own earlier background false alarm now **releases**
(standard release, settled and confirmed) before the real
stuck_sensor fault begins, so the channel is no longer already-latched
when it matters — `noticed`/`flagged` both flip False→True,
`already_latched` flips True→False. The same thing happens in
seed_203 for `noisy_sensor`/`fuel_flow`. Two real catches gained, both
previously-documented masking failures, not scorer noise — grace=0
(strict) scoring agrees exactly with the lenient scoring on both, and
on every other fault.

## Background false alarms: standard release working as intended

`without_expected_causes`, total background-false-alarm samples over
50 seeds, and how many of the 50 seeds each channel appears in at all:

| Channel | job 9 | eden job |
|---|---|---|
| battery_current | 67120 (50 seeds) | 19776 (16 seeds) |
| solar_current | 44729 (50) | 14019 (4) |
| thrust | 130345 (50) | 69143 (34) |
| velocity | 63190 (50) | 15656 (20) |
| attitude_rate | 46689 (18) | 40917 (50) |
| fuel_flow | 83850 (22) | 71174 (23) |
| avionics_bay_temp | 21642 (5) | 20119 (5) |
| battery_voltage (dying_battery, a real fault) | 878937 (50) | 880427 (50) — unchanged |
| engine_bay_temp (boom-classed) | 143999 (50) | 143999 (50) — unchanged |

All 7 non-excluded channels drop in total exposure. Four
(`battery_current`, `solar_current`, `thrust`, `velocity`) also touch
far fewer seeds — these were latching once and staying latched for
the whole run in every one of the 50; standard release now clears
them. `attitude_rate` and `fuel_flow` go the other way on seed-count
(18→50, 22→23) while their totals still drop — the same mechanism as
the seed_248/seed_203 catches above: a channel that used to latch
once and stay stuck for a lucky-unlucky subset of seeds now
latches-releases-relatches briefly in nearly every seed instead —
lower total exposure, spread wider, not a new failure mode. Standard
release fired 812 times across the batch releasing these same 7
channels, **identically in both scenarios** (same 812, same
per-channel counts, same seeds) — confirms it has no dependency on
the boom-confirmation mechanism, as designed.

`battery_voltage` and `engine_bay_temp` are correctly untouched: the
first is a real, ever-worsening fault that never actually settles
(standard release should never fire for it, and doesn't); the second
is boom-classed (standard release explicitly excludes boom faults —
see Sign-off rules in SPEC.md).

`with_expected_causes` shows the same direction on every channel, but
starting from a lower, different baseline for the engine/course-
correction-affected ones (`battery_current`, `engine_bay_temp`,
`solar_current`, `thrust`, `velocity`) — because the older,
pre-existing expected-cause exclusion (built before this task, "a
rise matching it is logged, not flagged") already keeps many of their
samples out of the background count in job 9 itself, before this
round's fixes exist at all. On top of that existing baseline, the
eden job still shows a further, smaller reduction on every one of
them except the two correctly-untouched channels — `engine_bay_temp`
is **exactly** 102023 in both (41 of 50 seeds, both jobs), and
`battery_voltage` exactly 878937/880427 as above.

## Ghost mode: a genuine new disagreement source, checked not hand-waved

131 `ghost_mode_disagreements`, identical seed-by-seed in both
scenarios (job 9 had 0 in every seed). Instrumented one seed directly
(seed_202, 5 disagreements) rather than assume the cause: **all 5 are
the new `RELEASE_CHECK` kind** (`GhostModeHarness.ghost_check_release`,
on `engine_bay_temp`) — the ghost's own value-vs-bounds check says
WITHHOLD while the real four-way sign-off, driven by ground-truth
fault-liveness rather than the live value, actually RELEASEs. Zero
disagreements come from the original FAULT-based ghost check
(`on_health_event`) in any seed checked — that mechanism is
unregressed. This is the "meaningful, not vacuous" disagreement
`ghost_mode.py`'s own docstring predicted: a kick still decaying the
instant the fault's own ground-truth window closes.

## What got worse, honestly

- 131 new ghost-mode disagreements exist that didn't before — real,
  but shown above to be the independent check doing its job, not a
  defect.
- `without_expected_causes` HOLD time rises by a negligible ~11s/seed
  mean (16733→16744, 0.07%) — the same relatch-cycling noise as the
  background-false-alarm spread above, not a real cost.
- `fuel_flow` and `attitude_rate` background false alarms now touch
  more seeds (22→23, 18→50) even though their total exposure drops —
  flagged above as the relatch pattern, not a new problem, but it is
  a genuine change in shape worth watching if a future round adds a
  "how many distinct latch episodes" metric.
- The commissioning check (clean, fault-free timeline, frozen
  blueprint/rule book, "reported as-is, not corrected") moves from
  27/1100 to 25/1100 false alarms on normal events across the batch —
  a small improvement, not a regression, and explained by the same
  mechanism: a background false alarm that used to stay latched for
  the rest of a clean run can now clear before a later normal event's
  window, so it no longer gets blamed for that later event too.

No regression found in fault detection (identical for 2 of 4 faults,
improved for the other 2 — see above), or in the main
false-alarms-on-normal-events score (647→645/1100 without expected
causes, 121→120/1100 with — both effectively flat, within the same
noise as everything else here).

## What this adds to "what wasn't done"

- "EDEN excused-vs-genuine and latch/standard release are still not
  built" (previous round's own line, above) — now built, as sim-only
  stand-ins (`sim/expected_cause_confirmation.py`,
  `sim/standard_release.py`); not yet real agent-to-agent traffic,
  since ETHAN/LUNAE have no real state to interrogate yet (see
  SPEC.md).
- The owning agent answering truthfully is untested this round —
  ground truth stands in for a real asked-and-answered exchange; see
  `ASSUMPTIONS.md` A85.
- The orchestrator's ghost now has something real to check for boom
  releases, but the orchestrator itself still doesn't control
  anything — ghost mode only, per Jay's own addendum.

# Fix-and-recover: backup battery switch (16 November 2026)

Branch `sim-fix-and-recover`. Built against the backlog item filed two
rounds ago (above): "the sim detects faults but never fixes anything —
HOLD stays ~78% because the dying battery is a real, never-fixed
fault." `dying_battery` (battery_voltage) is the one planted fault that
never naturally recovers (it HOLDS its decayed value permanently), so
it's the only one of the four that this round's fix list actually
reaches — `stuck_sensor`/`noisy_sensor`/`bad_engine_burn` have no
listed fix, unchanged.

Same 50 seeds (201–250), same frozen rule book, as job9/the EDEN
fault-clearing job, rescored with fix-and-recover wired in
(`bg_jobs/queue/job_fix_and_recover_50seeds.py`, output
`bg_jobs/queue/out/job_fix_and_recover_50seeds.json`, ~65.5 minutes,
~79s/seed). Compared directly against
`bg_jobs/queue/out/job_eden_fault_clearing_50seeds.json` (the prior
round's own result file) — not re-derived, not assumed.

## Every seed fixed it, none failed, exactly where it should

Every one of the 50 seeds proposes the fix for `dying_battery`, both
GRACIE and EDEN sign off, the switch is applied, and it works —
**50/50, zero exceptions, zero fix failures**. The other three
planted faults are correctly `refused_not_on_list` every time they
latch (`stuck_sensor`: 50/50 seeds; `bad_engine_burn`: 44/50 — the
other 6 never actually reach a FAULT-level latch on a non-boom channel
this seed; `noisy_sensor`: 18/50) — nothing changes for any of them,
no fix exists for them, same as before this round.

48/50 seeds' re-check passes clean; the remaining 2 (`seed_208`,
`seed_235`, both scenarios) show `recheck_refaulted` — the fixed
channel, now running on ordinary bounded noise instead of a permanent
decline, happens to cross its own level bound again within the first
re-check window by chance. The flag goes straight back up when that
happens (GRACIE's own ordinary re-latching, nothing new needed for
that half) — the re-check mechanism doing exactly its stated job.
A handful of other channels flag during a re-check window and get
logged `possibly_caused_by_fix`, for review only, never acted on: 5
entries without expected causes (`thrust` x2, `engine_bay_temp` x2,
`fuel_flow` x1), 2 with (`fuel_flow` x1, `engine_bay_temp` x1) — a
small, honest sample of exactly what the mechanism is for, not a sign
that the fix itself caused them (each is an ordinary background false
alarm on an unrelated channel that happened to land inside that
window by chance).

## HOLD time drops by roughly half, SAFE_MODE untouched

Both scenarios, mean per seed:

| | before (eden job) | after (fix-and-recover) | change |
|---|---|---|---|
| HOLD, without_expected_causes | 16744s | 8398s | −49.9% |
| HOLD, with_expected_causes | 16849s | 8729s | −48.2% |
| SAFE_MODE, without_expected_causes | 3462s | 3462s | 0.0% |
| SAFE_MODE, with_expected_causes | 3214s | 3214s | 0.0% |

SAFE_MODE (the boom path, untouched by this round) moves by exactly
0.0s in every seed — not "close to zero," identical. The HOLD drop
lands almost entirely in `MONITORING_NOMINAL` (+8341s/seed and
+8109s/seed respectively) — the craft actually gets to run normally
again once the dying battery is switched out, instead of holding for
the rest of the ~6-hour run on a fault nothing ever cleared.

## Release still waits on the sim's own answer sheet, not on the reading — this shapes the HOLD number above

Verified directly on seed 1 (`SCENARIO_SEED`, this project's fixed base
scenario, `timing_seed=None`): `dying_battery`'s ground-truth window is
400–3100s. GRACIE's latch first reaches FAULT and the fix is proposed,
signed off, and applied, all the SAME tick, t=834 — and the recovered
reading passes `eden.confirm_settled` immediately, that same tick, so
the reading itself is genuinely good from t=834 on. But
`standard_release.py`'s own "never release while the fault is still
live" check asks the fault's GROUND-TRUTH window, not the current
reading — `sim`'s own answer sheet, which a real craft would never
have — so release doesn't actually fire until t=3220 (3100 + the 120s
settle time): about 40 minutes (2386s) after the reading was already
good. Honest side effect of reusing `StandardRelease` UNCHANGED
(approved plan item 5), not a bug — but it means a real chunk of the
HOLD-time improvement reported above is still shaped by how long the
SIM says a fault's answer-sheet window runs, not by how long the actual
reading took to recover. What release should actually wait on once a
fix is applied (the current reading, a shorter confirm-only window,
something else) is an open design question — Jay's call, not changed
this round. See also "what wasn't done" below.

## What's still in HOLD

Even after the fix, HOLD is still ~39% of the mean run (8,398s of
~21,600s, `without_expected_causes`). From the already-saved per-seed
output (ground-truth fault windows plus each channel's own
`standard_release_log`, no rerun): the three faults with no listed fix
in `sim/blueprint.py`'s `FIX_LIST` are what keep it there. `stuck_sensor`
(`attitude_rate`) is the cleanest figure — latches in all 50 seeds and
holds for exactly 1,920s every single time (its 1,800s fault window
plus the mandatory 120s settle), zero variance. `noisy_sensor`
(`fuel_flow`, latches in 18/50 seeds) and `bad_engine_burn` (its three
non-boom channels, latches in 44/50 seeds) contribute more but far less
cleanly — where a release is recorded at all, `noisy_sensor` averages
roughly 4,290s and `bad_engine_burn` roughly 790s, both with wide
seed-to-seed spread, because their own jitter/kick shapes cross the
threshold repeatedly before properly settling. These three floor
estimates only sum to roughly 6,000s of the 8,398–8,729s mean — the rest
is `battery_voltage`'s own small post-release "latch flapping"
(HANDOVER.md item 2, ~1.5 extra releases/seed on its own background
noise), the handful of seeds where `noisy_sensor`/`bad_engine_burn`
never actually release before the run ends, and genuine overlap between
simultaneous HOLD-causing faults. None of that splits out exactly from
what this job saved (only the HOLD/MONITORING/SAFE_MODE bucket totals,
not a per-tick aggregate log tied to cause) — an exact breakdown would
need a fresh instrumented run, not done here.

## Fault detection: combined result byte-identical in every seed; three seeds attribute dying_battery to a different sense under STRICT (grace=0) scoring

Checked directly, every fault, every seed, both scenarios, both the
lenient (grace) and STRICT (grace=0) scorer: the **combined**
noticed/flagged delay for every one of the 4 planted faults is
byte-identical before vs after, in all 50 seeds — this round changes
*release*, not *detection*, and that's confirmed, not assumed.

Grace=0 (STRICT) scoring alone shows 3 seeds (`201`, `207`, `209`,
both scenarios) where a DIFFERENT individual sense gets credit for
`dying_battery`, even though the combined result is unchanged down to
the second:

| seed | before | after |
|---|---|---|
| 201 | stillness never noticed | stillness noticed+flagged at +2578s |
| 207 | leash noticed at +1813s (never flagged) | leash never noticed |
| 209 | leash noticed at +2051s (never flagged) | leash never noticed |

Explained, not hand-waved: `dying_battery`'s own ramp is a sustained,
one-directional decline for as long as it keeps running — exactly what
leash's slope check is built to notice, which is why it used to get
partial credit (`noticed`, never `flagged`) in seeds 207/209 under the
OLD code, where the decline just kept going, uninterrupted, for the
whole scoring window. Once the fix cuts that decline short partway
through the SAME window and substitutes ordinary bounded noise
instead, there's no sustained direction left for leash to notice.
Bounded noise has no such trend, but it does carry the same small,
designed, nonzero chance every other healthy channel's own readings
already carry of looking "too still" for one 120-second stretch by
chance (`STILLNESS_PCT=5`) — exactly what happens once in seed 201.
Not a detection regression: the fault is still first caught at exactly
523/577/567 seconds in, unchanged, in all three seeds — only which
*other* sense also happened to fire somewhere in the same long window
changed, because the signal itself changed shape partway through it.

## Standard release fixes battery_voltage — and reveals its own ordinary background noise, same masking shape as A76

`battery_voltage`'s own background-false-alarm sample count (outside
any fault/event window) drops by 94.6%, both scenarios:

| | before | after |
|---|---|---|
| battery_voltage, total over 50 seeds | 880,427 | 47,173 |
| battery_voltage, mean/seed | 17,609 | 943 |

Every other channel's background-false-alarm count is **exactly**
unchanged, both scenarios — `engine_bay_temp` 143,999/143,999 (without)
and 102,023/102,023 (with), `attitude_rate` 40,917/40,917, `fuel_flow`
71,174/71,174, and so on for every remaining channel. This round
touches nothing else.

The 94.6% drop isn't the channel getting quieter — it's the same A76
masking shape this project keeps finding, just revealed instead of
hidden this time: before the fix, `battery_voltage` was permanently
latched FAULT for virtually the whole ~21,600s run, which counted as
one enormous, continuous background-false-alarm stretch. After the
fix, the channel actually runs live on ordinary noise for most of the
run, and that ordinary noise has its own small, genuine chance of
drifting past the level bound now and then — the SAME thing every
other channel here already does (`fuel_flow`, `attitude_rate`, etc.),
just never visible on this channel before because nothing ever
released it. `standard_release` fires 125 times on `battery_voltage`
across the 50 seeds, not 50 — it now joins the backlog's own "latch
flapping" item (HANDOVER.md item 2): released, then occasionally
re-latches on its own noise later in the same run, then released
again, same cycling pattern `attitude_rate`/`fuel_flow` already showed
in the EDEN round.

## False alarms on normal events: the exact mechanism, confirmed by exactly which events flipped

| | before | after | change |
|---|---|---|---|
| without_expected_causes | 645/1100 | 550/1100 | −95 (−14.7%) |
| with_expected_causes | 120/1100 | 25/1100 | −95 (−79.2%) |

The same 95 flips, in both scenarios, on exactly two event/channel
pairs: `battery_switch_1`/`battery_voltage` (49 of 50 seeds) and
`battery_switch_2`/`battery_voltage` (46 of 50 seeds) — no other
event, no other channel, moves at all. Same masking mechanism as the
background-false-alarm finding above, just scored against normal
events instead of the open background: a battery-switch event that
happens to fall anywhere in `battery_voltage`'s former "latched
forever" stretch used to score as a false alarm on that event, purely
because the channel was already stuck FAULT for an unrelated reason —
not because the event itself did anything wrong. Once the channel is
released well before either battery-switch event in most seeds, that
coincidental scoring artifact mostly goes away.

## Ghost mode: a real, already-known blind spot, newly visible — not a new defect in this round's own code

`without_expected_causes`: 131 disagreements before, 131 after,
**identical seed-by-seed, zero change anywhere**. `with_expected_causes`:
131 → 190 (+59), concentrated in exactly 4 of 50 seeds (`207`: +12,
`221`: +3, `241`: +39, `247`: +5).

**Checked, not assumed, that none of this round's own new mechanism is
responsible**: every one of the 100 real mutual-sign-off decisions in
the batch (50 seeds × 2 scenarios) was independently recomputed against
ground truth (did `ghost_check_fix`'s own ground-truth-liveness view
match the real, value-based approval) — **zero disagreements**,
exactly the "always agrees in this round's real run" limit already
named in `sim/fix_and_recover.py`'s own module docstring and
`ASSUMPTIONS.md` A86.

Instrumented all four seeds directly, not just the largest one — same
method, every seed, rather than one case generalised: the pre-existing
`RELEASE_CHECK` disagreements (the boom-release ghost check, unchanged
mechanism from the EDEN round — 15/4/14/13 for seeds 207/221/241/247
respectively) are untouched in every one. The new 59 (`FAULT`-health
disagreements, from `agents/ghost_mode.py`'s `on_health_event` path) are
a different, already-documented gap — the module's own docstring,
points 1–4: ghost mode only ever looks at GRACIE's *aggregate*
`system_health`, never at a channel's own `excused` field, so it cannot
tell a correctly-excused boom reading apart from a genuine one.

Checked directly, every one of the 59, zero exceptions: each lands on a
tick where an `engine_burn`/`course_correction` event is active and
`engine_bay_temp`'s own LEVEL sense (the only BOOM-classed sense in this
project) has genuinely crossed into FAULT — the intended, expected
behaviour a boom event is supposed to cause. EDEN's real status
correctly stays MONITORING because the reading is excused; GRACIE's
aggregate `health_state` reads FAULT because `engine_bay_temp` really is
the worst (indeed the ONLY FAULT) channel in the whole rule book at that
exact tick, confirmed directly, not assumed. **Correcting this section's
own first-pass read of `seed_241`**: the aggregate FAULT is
`engine_bay_temp`'s OWN excused reading standing in for the whole
craft's health, not — as first written here — "some other channel...
independently non-nominal"; re-checked on all 59 instances and there is
no second channel involved in any of them. Ghost mode sees the aggregate
FAULT (genuinely caused by the very channel it's about to wrongly
second-guess) and says "should escalate" every time, disagreeing with
EDEN's correct real behaviour.

Per-seed, the pattern matches exactly: `seed_207` 12/12 on
`course_correction_2` (two short clusters inside the same event's
window — the signal dips back under the LEVEL threshold and re-crosses
it before the event ends), `seed_221` 3/3 and `seed_247` 5/5 both on
`engine_burn_2` (one cluster each), `seed_241` 39/39 on
`course_correction_2` (two clusters). **Before this round's fix**,
`dying_battery`'s own decay never naturally recovers (unchanged,
pre-existing behaviour of `sim/fault_injection.py`, untouched this
round) and its onset in every one of these four seeds comes well before
its own boom event — so `battery_voltage`'s own permanent, unrelated
HOLD kept EDEN's real status at HOLD through these exact same windows
too, which ACCIDENTALLY agreed with the ghost's "should escalate" view
for the wrong reason, in every seed, by construction, not something
that needed a from-scratch rerun of the old code to re-establish — the
same masking shape as everywhere else in this write-up, this time
hiding a ghost-mode blind spot instead of a real fault, not a new defect
this round's code introduced.

## What got worse, honestly

- 59 new ghost-mode disagreements in `with_expected_causes` (4/50
  seeds) — real, but shown above to be a pre-existing, already-named
  ghost-mode limitation (no per-channel excusal awareness) becoming
  visible once it's no longer accidentally masked, not a defect in
  this round's own new code (0/100 real sign-off decisions disagree
  with their own ground-truth check).
- `battery_voltage` joins the "latch flapping" channels (HANDOVER.md
  backlog item 2) — 125 standard releases over 50 seeds, not 50,
  because its own background noise now gets the same chance to
  (rarely) cross bounds that every other live channel already has.
- 3/50 seeds attribute `dying_battery` to a different individual sense
  under STRICT (grace=0) scoring (leash vs. stillness) — the combined
  result and the actual catch delay are byte-identical in all three;
  explained above, not a detection regression.
- `standard_release` fires 125 more times overall, entirely from the
  two items above — expected, not a cost.

No regression found in fault detection (byte-identical for all 4
faults, every seed, both scorers) or in the headline
false-alarms-on-normal-events score (both scenarios improve, explained
above as the same masking lift, not noise).

## What this adds to "what wasn't done"

- HANDOVER.md backlog item 1 ("the sim detects faults but never fixes
  anything") is now built — `sim/fix_and_recover.py`, this round.
- The "fix fails" path (the backup is also bad) is proven only by unit
  test (`sim/fix_and_recover_test.py`) — the real run's recovered
  series is always healthy, so 0/50 seeds exercise it for real. See
  `ASSUMPTIONS.md` A86.
- Backlog item 2 ("latch flapping... tie to a deep health sweep") now
  also names `battery_voltage`, not just `attitude_rate`/`fuel_flow`.
- Release timing after a fix still waits on the SIM's own ground-truth
  fault window, not on the reading — confirmed on seed 1: the reading
  recovers at t=834 (the same tick as the fix), but release doesn't
  fire until t=3220, about 40 minutes (2386s) later, because
  `StandardRelease` checks the fault's answer-sheet window, which a real
  craft wouldn't have. Shapes the HOLD numbers above (see "Release still
  waits on the sim's own answer sheet"). What release should wait for
  once a fix is applied — the current reading, a shorter confirm-only
  window, something else — is Jay's decision, not made this round.
- The ghost-mode gap this round surfaced (no per-channel excusal
  awareness) is itself a new, named thing to fix before the
  orchestrator gets any real authority — on top of the 131+59
  disagreements already needing explaining (SPEC.md's own handover
  criterion).
