// tests/esbmc_harness_gracie_rulebook.cpp
// AI Stack C++ Test Build — Jay Pratt + AI (Claude Sonnet 5, Anthropic). Added 2027-01-01.
//
// BUILD QUEUE ROUND 2, R4 (prep for Lucas Cordeiro / ESBMC verification
// -- see VERIFY.md). A small, self-contained harness over
// gracie_rulebook's real API (the CURRENT core -- see README.md's
// LEGACY NOTE; this is NOT gracie.hpp/gracie.cpp), driven with
// unconstrained (non-deterministic) inputs, with safety case C3 (the
// clock rule: "a reading timestamped earlier than the channel's last
// one is always flagged", src/gracie_rulebook.cpp's process_clock())
// written as a plain assert().
//
// __VERIFIER_nondet_double()/__VERIFIER_nondet_int() use the standard
// SV-COMP naming ESBMC recognises as a built-in: declared but
// deliberately left WITHOUT a definition under ESBMC_VERIFICATION, so
// ESBMC supplies each call with a fully unconstrained value of the
// stated type itself, rather than whatever a hand-written body would
// narrow it to. The #else branch is this project's own toolchains'
// sanity check ONLY (rand()-based, NOT symbolic, deterministic/
// unseeded for a reproducible ctest run) -- it exists purely so this
// file also compiles, links, and runs clean under the existing
// warnings-as-errors build without ESBMC in the loop, per Jay's
// instruction not to install/run ESBMC this round. See VERIFY.md for
// what's still Lucas's to confirm (exact invocation/flags).
//
// Deliberately NOT narrowed with __VERIFIER_assume() anywhere --
// every ChannelRule field (including linked_channel_count, which
// nothing here clamps to [0, kMaxLinkedChannels]) is left genuinely
// unconstrained. An out-of-range value reaching an unguarded array
// access is exactly the kind of memory-safety finding this harness
// exists to surface, not to hide behind an assumption. If Lucas wants
// a narrower first pass, assume() calls can be added back into
// nondet_rule() below.
#include <cassert>
#include <cstdlib>

#include "gracie_rulebook.hpp"

#ifdef ESBMC_VERIFICATION
extern "C" double __VERIFIER_nondet_double(void);
extern "C" int __VERIFIER_nondet_int(void);
#else
namespace {
double __VERIFIER_nondet_double(void) {
    return (static_cast<double>(std::rand()) / static_cast<double>(RAND_MAX) - 0.5) * 2.0e6;
}
int __VERIFIER_nondet_int(void) {
    return std::rand() - (RAND_MAX / 2);
}
}  // namespace
#endif

namespace {

// Small, fixed bound -- enough calls to exercise the leash ring's
// push/pop and the clock-fault ring's N-within-T escalation at least
// once each without growing the symbolic state past what a bounded
// check needs. Raise this (and ESBMC's own --unwind) for deeper
// coverage.
constexpr int kHarnessIterations = 4;

leon::ChannelRule nondet_rule() {
    leon::ChannelRule rule{};
    leon::fixed_string_set(&rule.name, "harness_channel");
    leon::fixed_string_set(&rule.units, "unit");
    rule.level_high = __VERIFIER_nondet_double();
    rule.level_low = __VERIFIER_nondet_double();
    rule.jump_limit = __VERIFIER_nondet_double();
    rule.leash_window_seconds = __VERIFIER_nondet_double();
    rule.leash_slope_limit = __VERIFIER_nondet_double();
    rule.leash_soft_duration_seconds = __VERIFIER_nondet_double();
    rule.leash_hard_duration_seconds = __VERIFIER_nondet_double();
    rule.stuck_window_seconds = __VERIFIER_nondet_double();
    rule.min_normal_noise = __VERIFIER_nondet_double();
    rule.level_fault_class = static_cast<leon::FaultClass>(__VERIFIER_nondet_int());
    rule.jump_fault_class = static_cast<leon::FaultClass>(__VERIFIER_nondet_int());
    rule.leash_soft_fault_class = static_cast<leon::FaultClass>(__VERIFIER_nondet_int());
    rule.leash_hard_fault_class = static_cast<leon::FaultClass>(__VERIFIER_nondet_int());
    rule.stillness_fault_class = static_cast<leon::FaultClass>(__VERIFIER_nondet_int());
    rule.clock_fault_class = static_cast<leon::FaultClass>(__VERIFIER_nondet_int());
    rule.clock_repeated_fault_class = static_cast<leon::FaultClass>(__VERIFIER_nondet_int());
    rule.clock_fault_repeat_count = __VERIFIER_nondet_int();
    rule.clock_fault_repeat_window_seconds = __VERIFIER_nondet_double();
    rule.linked_channel_count = __VERIFIER_nondet_int();  // deliberately unconstrained -- see file header
    rule.allow_steady = (__VERIFIER_nondet_int() != 0);
    return rule;
}

}  // namespace

int main() {
    // ~2.1MB -- far too large for a default thread stack, see this
    // struct's own comment in gracie_rulebook.hpp. Never a plain
    // stack local, same discipline as every other caller in this repo.
    static leon::GracieRulebookState state{};
    if (leon::gracie_rulebook_init(&state) != leon::Status::kOk) {
        return 1;
    }

    const leon::ChannelRule rule = nondet_rule();
    int channel_index = -1;
    if (leon::gracie_rulebook_add_channel(&state, "harness_channel", &rule, &channel_index)
        != leon::Status::kOk) {
        return 0;  // rejected registration -- nothing left to check this run
    }

    bool have_last_timestamp = false;
    double last_timestamp = 0.0;

    for (int i = 0; i < kHarnessIterations; ++i) {
        const double timestamp = __VERIFIER_nondet_double();
        const double value = __VERIFIER_nondet_double();
        const bool clock_violation_expected = have_last_timestamp && (timestamp < last_timestamp);

        leon::ProcessResult result{};
        const leon::Status status = leon::gracie_rulebook_process_reading(
            &state, channel_index, timestamp, value, &result);
        if (status == leon::Status::kRingOverflow) {
            return 0;  // documented, checked outcome (Rule 7) -- not a memory-safety bug
        }
        assert(status == leon::Status::kOk);

        // Safety case C3, the clock rule: an out-of-order timestamp is
        // ALWAYS flagged (severity -> FAULT). NOT asserted: causing_sense
        // == kClock/kClockRepeated -- caught failing on the very first
        // random run, investigated, and found to be this harness's own
        // assertion being too strong, not a gracie_rulebook.cpp bug:
        // process_level() (called right after process_clock() in the
        // documented, load-bearing order -- see gracie_rulebook_process_
        // reading()'s own comment) unconditionally overwrites causing_sense
        // to kLevel whenever THIS SAME reading's value also crosses
        // level_high/level_low, even though clock_event is still
        // correctly true and severity is still correctly FAULT.
        // "Whichever sense fires last this cycle wins the attribution"
        // is documented, intentional, faithful-port behaviour (same
        // hpp comment) -- the clock rule's own guarantee is about
        // severity/clock_event, not about which sense gets credited.
        if (clock_violation_expected) {
            assert(result.clock_event);
            assert(result.severity == leon::Severity::kFault);
        }

        have_last_timestamp = true;
        last_timestamp = timestamp;

        if (__VERIFIER_nondet_int() % 2 == 0) {
            const bool reset_leash_timer = (__VERIFIER_nondet_int() % 2 == 0);
            if (leon::gracie_rulebook_clear_fault(&state, channel_index, reset_leash_timer)
                != leon::Status::kOk) {
                return 1;
            }
        }
    }
    return 0;
}
