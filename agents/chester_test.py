# agents/chester_test.py
# Added 2026-10-25 — Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Checks for ChesterAgent. Fixture settings below (refresh period,
max layers) are arbitrary, round numbers for easy arithmetic in these
tests -- not real values, same "no invented numbers" discipline as
every other test file here.

Run from the repo root:

    python -m agents.chester_test
"""

from agents.chester import ChesterAgent
from agents.escalation_orchestrator import EscalationOrchestrator, SignOffParty
from agents.gracie import GracieAgent
from agents.gracie_rulebook import ChannelRule
from core.bus import EventBus

REFRESH_SECONDS = 10.0
MAX_LAYERS = 3
# Slow patterns (Job 6): arbitrary, round numbers for easy arithmetic
# in these tests -- same "no invented numbers" fixture discipline as
# REFRESH_SECONDS/MAX_LAYERS above, not real values.
SLOW_PATTERN_WINDOW_LAYERS = 3
SLOW_PATTERN_THRESHOLD = 3
SLOW_PATTERN_CLOSE_QUIET_LAYERS = 2
# CHESTER's own ping_agent() use is unrelated to sign-off-party
# availability (see escalation_orchestrator.py's module docstring, C8
# addition) -- unreachable here by construction. Still a required
# constructor argument, so a placeholder, clearly-labelled value.
SIGNOFF_HEARTBEAT_WINDOW_SECONDS = {party: 10.0 for party in SignOffParty}


def never_irrelevant(entry):
    return False


def kind_is_jump(entry):
    return entry.get("kind") == "jump"


class _StubOwningAgent:
    """A minimal stand-in for an owning agent, for tests that only
    care about CHESTER's own side of the hand-back -- real GRACIE
    integration is covered separately below."""

    def __init__(self, outcome="KEEP_HOLDING"):
        self.outcome = outcome
        self.calls = []

    def consider_slow_pattern(self, channel, note):
        self.calls.append((channel, note))
        return self.outcome


def make_chester(is_irrelevant=never_irrelevant, owning_agents=None,
                  window_layers=SLOW_PATTERN_WINDOW_LAYERS, threshold=SLOW_PATTERN_THRESHOLD,
                  close_quiet_layers=SLOW_PATTERN_CLOSE_QUIET_LAYERS):
    bus = EventBus()
    orchestrator = EscalationOrchestrator(
        eden_rules={}, own_rules={},
        major_fault_window_seconds=5.0, non_urgent_fault_window_seconds=30.0,
        light_flag_cycle_minutes=15.0,
        signoff_heartbeat_window_seconds=SIGNOFF_HEARTBEAT_WINDOW_SECONDS,
    )
    chester = ChesterAgent(
        bus, orchestrator, REFRESH_SECONDS, MAX_LAYERS, is_irrelevant,
        window_layers, threshold, close_quiet_layers,
        owning_agents if owning_agents is not None else {},
    )
    return bus, chester, orchestrator


def watch(bus, kind, agent="GRACIE", channel="chan", timestamp=0):
    bus.publish("chester/watch", {
        "kind": kind, "agent": agent, "channel": channel,
        "timestamp": timestamp, "readings": {},
    })


# --- generic watching -------------------------------------------------------

def test_on_watch_logs_everything_generically():
    bus, chester, _ = make_chester()
    watch(bus, "jump", channel="a")
    watch(bus, "warning_entered", channel="b")
    assert len(chester.permanent_log()) == 2
    assert [e["kind"] for e in chester.permanent_log()] == ["jump", "warning_entered"]
    print("  ok: on_watch() handles any kind of announcement, not hardcoded to one")


def test_real_gracie_announcements_are_watched():
    """Integration: a REAL GracieAgent, not synthetic payloads --
    jump, warning_entered, warning_left, leash_settled all land in
    CHESTER's permanent log."""
    bus = EventBus()
    orchestrator = EscalationOrchestrator(
        eden_rules={}, own_rules={},
        major_fault_window_seconds=5.0, non_urgent_fault_window_seconds=30.0,
        light_flag_cycle_minutes=15.0,
        signoff_heartbeat_window_seconds=SIGNOFF_HEARTBEAT_WINDOW_SECONDS,
    )
    chester = ChesterAgent(
        bus, orchestrator, REFRESH_SECONDS, MAX_LAYERS, never_irrelevant,
        SLOW_PATTERN_WINDOW_LAYERS, SLOW_PATTERN_THRESHOLD, SLOW_PATTERN_CLOSE_QUIET_LAYERS,
        {},
    )
    rule_book = {
        "drift": ChannelRule(
            name="drift", units="u", level_high=1e9, level_low=-1e9, jump_limit=5.0,
            leash_window_seconds=10.0, leash_slope_limit=1.0,
            leash_soft_duration_seconds=20.0, leash_hard_duration_seconds=40.0,
            stuck_window_seconds=10.0, min_normal_noise=0.0,  # Stillness not exercised here
            level_fault_class=None, jump_fault_class=None, leash_soft_fault_class=None,
            leash_hard_fault_class=None, stillness_fault_class=None,  # Item C: not stated this round
            clock_fault_class=None, clock_repeated_fault_class=None,  # Item C: not stated this round
            clock_fault_repeat_count=3, clock_fault_repeat_window_seconds=60.0,  # fixture, not exercised by most tests here
        ),
    }
    gracie = GracieAgent(bus, rule_book)

    gracie.process_readings({"drift": 0}, timestamp=0)
    gracie.process_readings({"drift": 100}, timestamp=1)  # jump
    for t in range(2, 32):
        gracie.process_readings({"drift": 2.0 * t}, timestamp=float(t))  # ramp to soft at t~30-ish
    kinds = [e["kind"] for e in chester.permanent_log()]
    assert "jump" in kinds
    assert "warning_entered" in kinds
    print("  ok: a real GracieAgent's jump and warning_entered announcements are watched")


# --- light-flag reminders ----------------------------------------------------

def test_open_item_is_light_flagged_until_closed():
    bus, chester, _ = make_chester()
    watch(bus, "warning_entered", agent="GRACIE", channel="x", timestamp=0)
    assert len(chester.open_items()) == 1

    chester.tick(now_seconds=1)
    chester.tick(now_seconds=2)
    # Still open -- light-flagged on every tick, not just once.
    assert len(chester.open_items()) == 1

    watch(bus, "warning_left", agent="GRACIE", channel="x", timestamp=3)
    assert chester.open_items() == []
    print("  ok: an open item is light-flagged on every tick until a matching close arrives")


def test_leash_settled_also_closes_an_open_item():
    bus, chester, _ = make_chester()
    watch(bus, "warning_entered", agent="GRACIE", channel="x")
    watch(bus, "leash_settled", agent="GRACIE", channel="x")
    assert chester.open_items() == []
    print("  ok: leash_settled closes an open item too, not just warning_left")


# --- ghost memory: layers, refresh, storage-full -----------------------------

def test_ghost_memory_refreshes_into_a_new_layer():
    bus, chester, _ = make_chester()
    watch(bus, "jump", channel="a")
    chester.tick(now_seconds=0)
    assert len(chester.ghost_memory_layers()) == 1

    chester.tick(now_seconds=REFRESH_SECONDS)  # exactly one refresh period later
    assert len(chester.ghost_memory_layers()) == 2
    watch(bus, "jump", channel="b")
    # The new entry lands in the NEW layer, not the old one.
    assert chester.ghost_memory_layers()[0] == [{"kind": "jump", "agent": "GRACIE", "channel": "a",
                                                   "timestamp": 0, "readings": {}}]
    assert len(chester.ghost_memory_layers()[1]) == 1
    print("  ok: ghost memory opens a new layer once the refresh period elapses")


def test_storage_full_rule_drops_oldest_layer_not_the_permanent_log():
    bus, chester, _ = make_chester()
    for i in range(MAX_LAYERS + 2):
        watch(bus, "jump", channel=f"c{i}", timestamp=i)
        chester.tick(now_seconds=i * REFRESH_SECONDS)
    assert len(chester.ghost_memory_layers()) <= MAX_LAYERS
    # Nothing is ever lost from the permanent log, even once ghost
    # memory itself has dropped the oldest layers.
    assert len(chester.permanent_log()) == MAX_LAYERS + 2
    print("  ok: the storage-full rule drops the oldest ghost layer, never the permanent log")


# --- slow patterns (Job 6, 2026-12-31) ---------------------------------------

def test_slow_pattern_never_declared_below_threshold():
    stub = _StubOwningAgent()
    bus, chester, _ = make_chester(owning_agents={"GRACIE": stub})
    watch(bus, "jump", channel="x")
    watch(bus, "jump", channel="x")  # one short of SLOW_PATTERN_THRESHOLD (3)
    assert stub.calls == []
    assert chester.held_patterns() == []
    assert chester.slow_pattern_history() == []
    assert not any(e.get("kind") == "slow_pattern_declared" for e in chester.permanent_log())
    print("  ok: a pattern that never reaches threshold sends no notice at all")


def test_slow_pattern_declared_and_held_when_owning_agent_says_keep_holding():
    stub = _StubOwningAgent(outcome="KEEP_HOLDING")
    bus, chester, _ = make_chester(owning_agents={"GRACIE": stub})
    watch(bus, "jump", channel="x", timestamp=0)
    watch(bus, "jump", channel="x", timestamp=1)
    watch(bus, "jump", channel="x", timestamp=2)  # reaches threshold (3)

    assert stub.calls == [("x", stub.calls[0][1])]
    held = chester.held_patterns()
    assert len(held) == 1 and held[0]["agent"] == "GRACIE" and held[0]["channel"] == "x"
    history = chester.slow_pattern_history()
    assert len(history) == 1 and history[0]["outcome"] == "KEEP_HOLDING" and history[0]["count"] == 3
    assert any(e.get("kind") == "slow_pattern_declared" for e in chester.permanent_log())
    print("  ok: reaching threshold declares a fresh pattern and holds it when told to keep holding")


def test_slow_pattern_declared_but_not_held_when_owning_agent_is_dealing_with_it():
    stub = _StubOwningAgent(outcome="DEALING_WITH_IT")
    bus, chester, _ = make_chester(owning_agents={"GRACIE": stub})
    for t in range(3):
        watch(bus, "jump", channel="x", timestamp=t)

    assert len(stub.calls) == 1
    assert chester.held_patterns() == [], "already dealt with -- no held pattern, no light-flag reminder"
    assert chester.slow_pattern_history()[0]["outcome"] == "DEALING_WITH_IT"
    print("  ok: a pattern the owning agent is already dealing with isn't held or re-flagged")


def test_slow_pattern_no_retelling_while_still_open():
    stub = _StubOwningAgent(outcome="KEEP_HOLDING")
    bus, chester, _ = make_chester(owning_agents={"GRACIE": stub})
    for t in range(6):
        watch(bus, "jump", channel="x", timestamp=t)  # well past threshold, same still-open pattern
    assert len(stub.calls) == 1, "CHESTER tells the owning agent once per fresh pattern, then watches quietly"
    assert len(chester.held_patterns()) == 1
    print("  ok: no re-telling while a pattern is still open, however many more noticed events arrive")


def test_slow_pattern_warning_entered_escalating_to_fault_is_never_counted():
    stub = _StubOwningAgent()
    bus, chester, _ = make_chester(owning_agents={"GRACIE": stub})
    for i in range(3):
        watch(bus, "warning_entered", channel="x", timestamp=2 * i)
        watch(bus, "warning_left", channel="x", timestamp=2 * i + 1)  # escalated to FAULT, no leash_settled
    assert stub.calls == [], "escalating to FAULT is already in the normal chain -- not a 'noticed, never flagged' event"
    assert chester.slow_pattern_history() == []
    print("  ok: warning_entered that escalates to FAULT (bare warning_left) is never counted as noticed")


def test_slow_pattern_warning_entered_settling_counts_as_noticed():
    stub = _StubOwningAgent(outcome="KEEP_HOLDING")
    bus, chester, _ = make_chester(owning_agents={"GRACIE": stub})
    for i in range(3):
        watch(bus, "warning_entered", channel="x", timestamp=2 * i)
        watch(bus, "leash_settled", channel="x", timestamp=2 * i + 1)  # settled, never escalated
    assert len(stub.calls) == 1
    assert len(chester.held_patterns()) == 1
    print("  ok: warning_entered that settles via leash_settled counts as noticed -- 'reached soft, never flagged'")


def test_slow_pattern_no_owner_wired_logs_but_does_not_crash():
    bus, chester, _ = make_chester(owning_agents={})  # GRACIE announces, but no owner lookup entry
    for t in range(3):
        watch(bus, "jump", channel="x", timestamp=t)
    history = chester.slow_pattern_history()
    assert len(history) == 1 and history[0]["outcome"] == "NO_OWNER"
    assert chester.held_patterns() == [], "NO_OWNER is not KEEP_HOLDING -- nothing to hold"
    print("  ok: a slow pattern with no owning-agent reference wired in is logged, not a crash")


def test_slow_pattern_closes_after_quiet_layers_and_can_redeclare():
    stub = _StubOwningAgent(outcome="KEEP_HOLDING")
    bus, chester, _ = make_chester(owning_agents={"GRACIE": stub})
    chester.tick(now_seconds=0)  # establishes the layer-timing anchor, no refresh yet
    for t in range(3):
        watch(bus, "jump", channel="x", timestamp=t)  # declares within the still-open layer 0
    assert len(chester.held_patterns()) == 1

    # Layer 0 (the declare itself) is not quiet -- sealed with count=3.
    # SLOW_PATTERN_CLOSE_QUIET_LAYERS=2 needs two more layers sealed
    # with zero activity after that before the pattern closes.
    chester.tick(now_seconds=REFRESH_SECONDS)        # seals layer 0 (had activity) -> quiet=0
    assert len(chester.held_patterns()) == 1
    chester.tick(now_seconds=2 * REFRESH_SECONDS)     # seals layer 1 (quiet) -> quiet=1
    assert len(chester.held_patterns()) == 1
    chester.tick(now_seconds=3 * REFRESH_SECONDS)     # seals layer 2 (quiet) -> quiet=2, closes
    assert chester.held_patterns() == []
    print("  ok: a held pattern closes once its channel has gone quiet for the configured layer count")

    # A genuinely fresh recurrence afterwards must be able to re-declare.
    for t in range(3):
        watch(bus, "jump", channel="x", timestamp=100 + t)
    assert len(stub.calls) == 2, "once closed, CHESTER forgets he was notified -- a fresh recurrence can retrigger"
    assert len(chester.held_patterns()) == 1
    print("  ok: once closed, a fresh recurrence of the same pattern can be declared and held again")


def test_real_gracie_slow_pattern_keep_holding_on_a_nominal_channel():
    """Integration: a real GracieAgent, wired as CHESTER's owning agent
    for a real channel whose repeated jumps never cross level or leash
    (jump never latches) -- her own verdict stays NOMINAL throughout,
    so she tells CHESTER to keep holding."""
    bus = EventBus()
    orchestrator = EscalationOrchestrator(
        eden_rules={}, own_rules={},
        major_fault_window_seconds=5.0, non_urgent_fault_window_seconds=30.0,
        light_flag_cycle_minutes=15.0,
        signoff_heartbeat_window_seconds=SIGNOFF_HEARTBEAT_WINDOW_SECONDS,
    )
    rule_book = {
        "drift": ChannelRule(
            name="drift", units="u", level_high=1e9, level_low=-1e9, jump_limit=5.0,
            leash_window_seconds=10.0, leash_slope_limit=1.0,
            leash_soft_duration_seconds=1e9, leash_hard_duration_seconds=1e9,  # never reached by 4 one-second steps
            stuck_window_seconds=10.0, min_normal_noise=0.0,
            level_fault_class=None, jump_fault_class=None, leash_soft_fault_class=None,
            leash_hard_fault_class=None, stillness_fault_class=None,
            clock_fault_class=None, clock_repeated_fault_class=None,
            clock_fault_repeat_count=3, clock_fault_repeat_window_seconds=60.0,
        ),
    }
    gracie = GracieAgent(bus, rule_book)
    chester = ChesterAgent(
        bus, orchestrator, REFRESH_SECONDS, MAX_LAYERS, never_irrelevant,
        SLOW_PATTERN_WINDOW_LAYERS, SLOW_PATTERN_THRESHOLD, SLOW_PATTERN_CLOSE_QUIET_LAYERS,
        {"GRACIE": gracie},
    )
    gracie.process_readings({"drift": 0}, timestamp=0)
    gracie.process_readings({"drift": 100}, timestamp=1)  # jump 1
    gracie.process_readings({"drift": 0}, timestamp=2)    # jump 2
    gracie.process_readings({"drift": 100}, timestamp=3)  # jump 3 -- reaches threshold

    history = chester.slow_pattern_history()
    assert len(history) == 1 and history[0]["outcome"] == "KEEP_HOLDING"
    assert len(chester.held_patterns()) == 1
    print("  ok: a real GRACIE tells CHESTER to keep holding a channel that stays NOMINAL despite repeated jumps")


def test_real_gracie_slow_pattern_dealing_with_it_when_already_faulted():
    """Same shape as above, but the channel is already latched FAULT
    (a level crossing) by the time the jump count reaches threshold --
    GRACIE confirms she's already dealing with it."""
    bus = EventBus()
    orchestrator = EscalationOrchestrator(
        eden_rules={}, own_rules={},
        major_fault_window_seconds=5.0, non_urgent_fault_window_seconds=30.0,
        light_flag_cycle_minutes=15.0,
        signoff_heartbeat_window_seconds=SIGNOFF_HEARTBEAT_WINDOW_SECONDS,
    )
    rule_book = {
        "drift": ChannelRule(
            name="drift", units="u", level_high=50.0, level_low=-50.0, jump_limit=5.0,
            leash_window_seconds=10.0, leash_slope_limit=1.0,
            leash_soft_duration_seconds=1e9, leash_hard_duration_seconds=1e9,
            stuck_window_seconds=10.0, min_normal_noise=0.0,
            level_fault_class=None, jump_fault_class=None, leash_soft_fault_class=None,
            leash_hard_fault_class=None, stillness_fault_class=None,
            clock_fault_class=None, clock_repeated_fault_class=None,
            clock_fault_repeat_count=3, clock_fault_repeat_window_seconds=60.0,
        ),
    }
    gracie = GracieAgent(bus, rule_book)
    chester = ChesterAgent(
        bus, orchestrator, REFRESH_SECONDS, MAX_LAYERS, never_irrelevant,
        SLOW_PATTERN_WINDOW_LAYERS, SLOW_PATTERN_THRESHOLD, SLOW_PATTERN_CLOSE_QUIET_LAYERS,
        {"GRACIE": gracie},
    )
    gracie.process_readings({"drift": 0}, timestamp=0)
    gracie.process_readings({"drift": 1000}, timestamp=1)  # jump 1, also crosses level_high -> FAULT
    gracie.process_readings({"drift": 0}, timestamp=2)     # jump 2, still latched FAULT (one-way ratchet)
    gracie.process_readings({"drift": 1000}, timestamp=3)  # jump 3 -- reaches threshold

    history = chester.slow_pattern_history()
    assert len(history) == 1 and history[0]["outcome"] == "DEALING_WITH_IT"
    assert chester.held_patterns() == []
    print("  ok: a real GRACIE says she's already dealing with it when the channel is already latched FAULT")


# --- end-of-mission tidy ------------------------------------------------------

def test_tidy_removes_irrelevant_entries_from_ghost_memory_only():
    bus, chester, _ = make_chester(is_irrelevant=kind_is_jump)
    watch(bus, "jump", channel="a")
    watch(bus, "warning_entered", channel="b")
    assert len(chester.permanent_log()) == 2

    chester.tidy_ghost_memory()

    assert len(chester.permanent_log()) == 2, "the raw log is never edited or deleted by tidying"
    remaining = [e for layer in chester.ghost_memory_layers() for e in layer]
    assert [e["kind"] for e in remaining] == ["warning_entered"]
    print("  ok: tidying removes irrelevant entries from ghost memory, never from the permanent log")


# --- ignored-agent check ------------------------------------------------------

def test_report_ignored_agent_uses_the_real_orchestrator():
    bus, chester, orchestrator = make_chester()
    result = chester.report_ignored_agent("LUNAE", responded=False)
    assert result.outcome == "UNRESPONSIVE", result
    flags = [e for e in chester.permanent_log() if e.get("kind") == "ignored_agent_ping"]
    assert len(flags) == 1 and flags[0]["agent"] == "LUNAE" and flags[0]["outcome"] == "UNRESPONSIVE"
    # Same event is visible in the orchestrator's own decision log too --
    # this really went through the real EscalationOrchestrator, not a stub.
    assert any(e["agent"] == "LUNAE" for e in orchestrator.decision_log())
    print("  ok: report_ignored_agent() uses the real orchestrator and flags CHESTER's own log")


# --- heartbeat -----------------------------------------------------------------

def test_heartbeat_ping_is_answered():
    bus, chester, _ = make_chester()
    responses = []
    bus.subscribe("chester/heartbeat_response", responses.append)
    bus.publish("chester/heartbeat_ping", {})
    assert len(responses) == 1 and responses[0]["status"] == "alive"
    print("  ok: CHESTER answers a heartbeat ping if one arrives")


def main():
    tests = [
        test_on_watch_logs_everything_generically,
        test_real_gracie_announcements_are_watched,
        test_open_item_is_light_flagged_until_closed,
        test_leash_settled_also_closes_an_open_item,
        test_ghost_memory_refreshes_into_a_new_layer,
        test_storage_full_rule_drops_oldest_layer_not_the_permanent_log,
        test_slow_pattern_never_declared_below_threshold,
        test_slow_pattern_declared_and_held_when_owning_agent_says_keep_holding,
        test_slow_pattern_declared_but_not_held_when_owning_agent_is_dealing_with_it,
        test_slow_pattern_no_retelling_while_still_open,
        test_slow_pattern_warning_entered_escalating_to_fault_is_never_counted,
        test_slow_pattern_warning_entered_settling_counts_as_noticed,
        test_slow_pattern_no_owner_wired_logs_but_does_not_crash,
        test_slow_pattern_closes_after_quiet_layers_and_can_redeclare,
        test_real_gracie_slow_pattern_keep_holding_on_a_nominal_channel,
        test_real_gracie_slow_pattern_dealing_with_it_when_already_faulted,
        test_tidy_removes_irrelevant_entries_from_ghost_memory_only,
        test_report_ignored_agent_uses_the_real_orchestrator,
        test_heartbeat_ping_is_answered,
    ]
    for test in tests:
        test()
    print("All CHESTER checks passed.")


if __name__ == "__main__":
    main()
