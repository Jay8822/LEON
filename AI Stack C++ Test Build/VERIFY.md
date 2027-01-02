# Verification notes (for Lucas Cordeiro / ESBMC)

Written 2027-01-01, BUILD QUEUE ROUND 2, R4. This round only *prepares*
for ESBMC — nothing here has actually been run through it (Jay's
instruction: don't install or run ESBMC this round). Everything below
is what we'd check ourselves first if we had it; please correct
anything that doesn't match how you'd actually run it.

## 1. Which files are the current core

**`include/gracie_rulebook.hpp` + `src/gracie_rulebook.cpp`** — this is
the one to point ESBMC at. It's the per-channel rule-book port of
GRACIE's current Python design (`agents/gracie.py` + `agents/
gracie_rulebook.py`): level crossing (with the one-way ratchet to
FAULT), jump, leash (ring-buffer windowed slope, soft/hard duration
state machine), Stillness, and clock health.

**NOT `gracie.hpp`/`gracie.cpp`** (and not `eden.hpp`/`eden.cpp`,
`coordinator.hpp`/`coordinator.cpp`, `main.cpp`, which only ever drive
that legacy pair). That's the *original* 2026-07-26 scaffolding (a
single flat temp_c/radiation threshold check) — superseded, kept
**unmodified** purely so `test_gracie` and the `leon_sim` demo keep
building. See `README.md`'s "LEGACY NOTE" for the full history; it
says directly that this folder may be read by you for exactly this
reason, so an outside reviewer doesn't open `gracie.hpp` first and
mistake it for the current design.

`gracie_rulebook` is a standalone library — **not yet wired into
`leon_sim`'s cyclic executive** (nothing downstream consumes its
per-channel output yet). Out of its own stated scope (confirmed with
Jay before it was built, see the `.hpp` file's header comment): the
`expected_causes` input to level, the Diagnostic checklist, and
CHESTER's side (no EventBus, no aggregate multi-channel rollup).

## 2. How to build

CMake 3.14+, C++14. From this folder:

```
cmake -S . -B build
cmake --build build
ctest --test-dir build
```

Power-of-10 Rule 10 (every warning on, zero warnings) applies to
*every* target via `CMakeLists.txt`'s top-level `add_compile_options`:
`/W4 /WX` under MSVC, `-Wall -Wextra -Wpedantic -Werror -Wconversion
-Wshadow -fno-exceptions -fno-rtti` otherwise. The harness below
(item 3) compiles clean under this, same as everything else here.

`gracie_rulebook`'s fixed capacities (`include/leon_config.hpp`, all
Power-of-10 Rule 3 — no heap after init):

| Constant | Value | What it bounds |
|---|---|---|
| `kMaxChannels` | 64 | registered channels per `GracieRulebookState` |
| `kMaxLinkedChannels` | 8 | `ChannelRule.linked_channel_names` |
| `kLeashRingCapacity` | 2,048 | leash's windowed-slope ring per channel |
| `kStillnessRingCapacity` | 2,048 (same as leash) | Stillness's min/max-spread ring per channel |
| `kMaxClockFaultOccurrences` | 32 | clock-fault N-within-T occurrence ring per channel |

`GracieRulebookState` itself is ~2.1MB (`kMaxChannels` x the ring
buffers) — too large for a default thread stack. Every existing
caller (`tests/test_gracie_rulebook.cpp`, `tests/
proof_gracie_rulebook.cpp`, and the new harness below) gives it
`static` storage, never a plain local. Worth knowing if you write
your own driver instead of using the harness as-is.

## 3. The harness: `tests/esbmc_harness_gracie_rulebook.cpp`

What we'd like checked first, per Jay:

- **Memory safety** — no overflows, no out-of-bounds access, across
  the fixed-size structures in the table above.
- **The clock rule (safety case C3)** — "a reading timestamped earlier
  than this channel's last one is always flagged" (`src/
  gracie_rulebook.cpp`'s `process_clock()`, called first, before
  level/jump/leash/Stillness ever touch the timestamp). Written as a
  plain `assert()` in the harness: whenever a reading's timestamp is
  earlier than the same channel's previous one, `clock_event` must be
  true and `severity` must be `kFault`.

  **Not asserted: `causing_sense == kClock`/`kClockRepeated`.** Caught
  failing on the harness's own very first random run while building
  this — investigated, and it's this harness's own assertion having
  been too strong, not a `gracie_rulebook.cpp` bug: `process_level()`
  runs right after `process_clock()` in the same cycle (the order is
  documented as load-bearing in `gracie_rulebook_process_reading()`'s
  own comment) and unconditionally overwrites `causing_sense` to
  `kLevel` if *that same reading's value* also happens to cross
  `level_high`/`level_low` — even though `clock_event`/`severity` are
  still correctly reported. "Whichever sense fires last this cycle
  wins the attribution" is intentional, faithful-port behaviour (same
  comment) — the clock rule's own guarantee is about detection
  (severity), not about which sense gets credited when more than one
  fires the same cycle. Left in the file's header comment so it isn't
  silently lost.

The harness calls `gracie_rulebook_init` → `gracie_rulebook_add_channel`
(one channel, every numeric `ChannelRule` field unconstrained) → a
small fixed loop (`kHarnessIterations = 4`, raise alongside ESBMC's own
`--unwind` for deeper coverage) of `gracie_rulebook_process_reading`
with unconstrained `timestamp`/`value`, optionally calling
`gracie_rulebook_clear_fault` in between.

**Deliberately not narrowed with any `assume()`.** Every `ChannelRule`
field — including `linked_channel_count`, which nothing in the harness
clamps to `[0, kMaxLinkedChannels]` — is left genuinely unconstrained.
An out-of-range value reaching an unguarded array access is exactly
the kind of finding this exists to surface, not to hide behind an
assumption. If you want a narrower first pass (faster turnaround
before opening the full input space), `__VERIFIER_assume()` calls slot
straight into `nondet_rule()`.

**Nondet values.** `__VERIFIER_nondet_double()`/`__VERIFIER_nondet_int()`
use the standard SV-COMP naming. Under `-DESBMC_VERIFICATION` they're
declared `extern "C"` with **no definition anywhere in the file** —
intentional, so ESBMC's own built-in handling gives each call a fully
unconstrained value rather than whatever a hand-written body would
narrow it to. Without that macro (this project's own MSVC/clang/
MinGW-gcc builds), a small `rand()`-based fallback is compiled in
instead — **not symbolic**, only there so the file also compiles,
links, and runs clean outside ESBMC (wired into `CMakeLists.txt` as
`esbmc_harness_gracie_rulebook`, registered with `ctest` as
`esbmc_harness_sanity` — unseeded, so it's a deterministic smoke check,
not a fuzz campaign). **This sanity check is not a substitute for an
actual ESBMC run** — it only proves the harness itself behaves
sensibly under one fixed pseudo-random sequence.

**What we genuinely don't know, and didn't try to guess:** the exact
ESBMC invocation you'll want (frontend flags for this being C++, not
C; `--unwind` bound; whether your build wants `ESBMC_VERIFICATION`
defined via `-D` or some other mechanism; whether it wants
`__VERIFIER_nondet_*` left undefined the way we assumed, or supplied
from a separate stub translation unit instead). We didn't install or
run ESBMC this round, so none of that has been tried — please treat
the macro/naming choices above as a starting guess, not a tested
contract.

## 4. What this harness does NOT cover

- **The second half of the clock rule.** `process_clock()` doesn't only
  flag the out-of-order reading (section 3's assertion) — on the same
  violation it also resets the time-based senses so none of them carry
  a stale sample across the gap: jump's last-sample (`has_last_sample
  = false`), and both the leash ring and the Stillness ring (`ring_head`/
  `ring_count`, `stillness_ring_head`/`stillness_ring_count`, all zeroed).
  None of that is asserted in the harness yet — it only checks
  `clock_event`/`severity` on the violating call itself, never that the
  *next* reading on that channel reseeds jump/leash/Stillness from
  scratch instead of computing a slope or jump across the discarded gap.
  Worth adding before relying on this harness for C3 as a whole.
- `gracie_rulebook_resolve_fault_class()` and
  `gracie_rulebook_clear_fault_all()` — not exercised at all this
  round; not asked for as "checked first."
- Anything in the legacy `gracie.hpp`/`eden.hpp`/`coordinator.hpp`
  pair — superseded, see item 1.
- Cross-language equivalence with the Python `agents/gracie.py` — a
  different, already-done proof (see `README.md`'s "gracie_rulebook"
  section and `tests/proof_gracie_rulebook.cpp`), not what ESBMC is
  for.
