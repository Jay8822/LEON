# agents/chester.py
# Added 2026-10-25 — Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""CHESTER — SPEC.md's "ship-wide watcher, no authority" section. A
PA for the agents, not a manager: he watches, remembers, keeps timers,
and tells the relevant agent, but the owning agent still makes every
decision. Built against the plan agreed in "Ccode update.txt" history
(Job 4 of that round, then Part 3 of the follow-up round that also
extended GRACIE's announcements and gave the orchestrator a real
ping_agent() method).

Interpretive calls made, agreed with Jay before building:

1. CHESTER keeps his OWN, independent record of leash timing from
   what GRACIE announces on "chester/watch" -- he does not replace or
   duplicate GRACIE's own internal tracking (agents/gracie.py's
   _ChannelState), which stays exactly as it is. Whether leash timing
   ever actually moves out of GRACIE and into CHESTER is a separate,
   later decision -- not made here, and would be a GRACIE change.
2. on_watch() handles whatever "kind" of announcement arrives
   generically -- it doesn't hardcode to "leash_settled" the way the
   very first version of this idea might have. With GRACIE now
   announcing "jump", "warning_entered", "warning_left" and
   "leash_settled" (agents/gracie.py, module docstring point 10),
   this is tested against all four, against a REAL GracieAgent, not
   just synthetic payloads.
3. The ignored-agent check uses the real EscalationOrchestrator.
   ping_agent() (added alongside this), not a stub -- CHESTER still
   doesn't ping the agent himself (he has no bus-level "are you alive"
   mechanism of his own); `responded` is supplied by the caller, same
   as the orchestrator's own method takes it from CHESTER rather than
   performing the ping itself. See ping_agent()'s own docstring in
   agents/escalation_orchestrator.py for why.
4. CHESTER can answer a heartbeat ping if one ever arrives
   (on_heartbeat_ping()) -- but the actual system-wide heartbeat
   mechanism (who pings whom, how often, what happens if nobody
   answers) doesn't exist anywhere in this codebase yet, for any
   component. Building that is separate, future, cross-cutting work,
   not part of building CHESTER himself.
5. Ghost memory: a "layer" is everything CHESTER received in one
   refresh window (refresh_period_seconds -- a rule-book setting, no
   default, "10 minutes is the intended starting value" per SPEC.md,
   not claimed as a real number yet). max_layers (also no default) is
   when the storage-full rule kicks in: the OLDEST layer is dropped
   from ghost memory once there are too many -- never from the
   permanent log, which is written to immediately on receipt and
   never edited or deleted, so "only once safely logged" is always
   already true by the time a layer would be dropped. A human is
   flagged one layer before that point (max_layers - 1), not only at
   the moment of eviction. End-of-mission/day tidying
   (tidy_ghost_memory()) removes whatever an injected `is_irrelevant`
   predicate (a rule-book-driven filter, no default -- "irrelevant"
   is defined by the rule book, not by CHESTER) says doesn't matter
   any more, from the CURRENT ghost-memory layers only -- the
   permanent log is never touched by tidying either.

Light-flag reminders: an item "opens" when a "warning_entered"
announcement arrives, and "closes" when a matching "warning_left" or
"leash_settled" arrives for the same (agent, channel). Each light_flag_
tick() call re-flags every still-open item -- the repetition is the
point (same "not an active alert, just a recurring reminder" idea as
EscalationOrchestrator's own light_flag_tick()), not something to
suppress on repeat calls.

6. Slow patterns -- added 2026-12-31 (Job 6, "Ccode update.txt", "JAY --
   JOB 6 ANSWERS"). SPEC.md's "repeating coincidences" bullet has two
   different readings; Jay picked Candidate B: sustained "noticed,
   never flagged" activity on ONE channel -- jump, or a leash pull that
   reaches soft but never escalates to FAULT -- the already-proven gap
   from sim/RESULTS.md and confirmed at full scale in real_data_tests/
   esa_adb/RESULTS.md (leash never fires once across all 105 monitored
   channels, while jump fires in the millions).

   Mechanism, per (agent, channel):
   - CHESTER counts "noticed" events -- every "jump", and every
     "warning_entered" that resolves via "leash_settled" rather than
     escalating to FAULT (a bare "warning_left" with no matching
     "leash_settled" means it already escalated through the normal
     chain -- see on_watch()) -- across the last
     `slow_pattern_window_layers` of his own ghost-memory layers
     (Jay's answer 2: reuse the existing layering, not a new timer).
   - A fresh pattern is declared the moment that count first reaches
     `slow_pattern_threshold` (Jay's answer 3) since the pattern was
     last closed. CHESTER tells the owning agent exactly once per
     fresh pattern (owning_agents[agent].consider_slow_pattern(channel,
     note)) and then watches quietly -- no re-telling while it's still
     open (Jay's answer 5).
   - The owning agent decides, from its OWN existing verdict for that
     channel, not a new check CHESTER invents. "Already dealing with
     it" (already WARNING/FAULT) gets logged and nothing more. "Keep
     holding" (still NOMINAL by the agent's own rule book despite the
     repetition) adds the channel to held_patterns(), which gets the
     same recurring light-flag reminder as open_items(), every tick,
     until it closes.
   - A pattern (held or not) closes once the channel goes
     `slow_pattern_close_quiet_layers` consecutive layers with zero
     noticed events (Jay's answer 4) -- CHESTER then forgets it was
     notified, so a genuinely fresh recurrence later can trigger again.
   - owning_agents is a plain {agent_name: agent_object} lookup (Jay's
     answer 6): generic, so any later-announcing agent can be added,
     but only GRACIE is wired in today -- she's the only one who
     announces on "chester/watch" at all (see agents/gracie.py).
     CHESTER never flags or acts on his own either way -- same "PA, not
     a manager" rule as everything else in this file.

No invented numbers: refresh_period_seconds, max_layers, is_irrelevant,
slow_pattern_window_layers, slow_pattern_threshold,
slow_pattern_close_quiet_layers and owning_agents are all required
constructor arguments, no defaults.
"""

from collections import deque
from typing import Callable, Deque, Dict, List, Optional, Tuple

from core.bus import EventBus
from core.logger import setup_agent_logger

# Kinds that close an open "entered WARNING" item.
_CLOSING_KINDS = {"warning_left", "leash_settled"}


class ChesterAgent:
    def __init__(
        self,
        bus: EventBus,
        orchestrator,
        refresh_period_seconds: float,
        max_layers: int,
        is_irrelevant: Callable[[dict], bool],
        slow_pattern_window_layers: int,
        slow_pattern_threshold: int,
        slow_pattern_close_quiet_layers: int,
        owning_agents: Dict[str, object],
    ):
        self.logger = setup_agent_logger("chester")
        self.bus = bus
        self.orchestrator = orchestrator
        self.refresh_period_seconds = refresh_period_seconds
        self.max_layers = max_layers
        self.is_irrelevant = is_irrelevant
        self.slow_pattern_window_layers = slow_pattern_window_layers
        self.slow_pattern_threshold = slow_pattern_threshold
        self.slow_pattern_close_quiet_layers = slow_pattern_close_quiet_layers
        self.owning_agents = owning_agents

        self._permanent_log: List[dict] = []  # raw log -- never edited, never deleted
        self._layers: Deque[List[dict]] = deque()
        self._current_layer: List[dict] = []
        self._layer_started_at: Optional[float] = None
        self._open_items: Dict[Tuple[str, str], dict] = {}  # (agent, channel) -> entry

        # Slow patterns (module docstring, point 6). Per (agent, channel):
        # _slow_pattern_counts -- deque of "noticed" counts, one per
        # ghost-memory layer, rightmost always the CURRENT (still open)
        # layer, trimmed to slow_pattern_window_layers from the left.
        # _slow_pattern_notified -- present only while CHESTER has told
        # the owning agent about the still-open pattern (any outcome);
        # maps to that outcome. _held_patterns -- subset of notified
        # channels where the owning agent said "keep holding"; gets the
        # recurring light-flag reminder. _slow_pattern_quiet -- per
        # notified key, consecutive sealed layers with zero noticed
        # events, used to close the pattern. _slow_pattern_history --
        # every fresh pattern ever declared, for traceability/reporting.
        self._slow_pattern_counts: Dict[Tuple[str, str], Deque[int]] = {}
        self._slow_pattern_notified: Dict[Tuple[str, str], str] = {}
        self._held_patterns: Dict[Tuple[str, str], dict] = {}
        self._slow_pattern_quiet: Dict[Tuple[str, str], int] = {}
        self._slow_pattern_history: List[dict] = []

        self.bus.subscribe("chester/watch", self.on_watch)
        self.bus.subscribe("chester/heartbeat_ping", self.on_heartbeat_ping)
        self._layers.append(self._current_layer)

    # --- watching -------------------------------------------------------
    def on_watch(self, payload: dict):
        """Generic -- handles whatever "kind" of announcement arrives,
        per module docstring point 2."""
        entry = dict(payload)
        self._permanent_log.append(entry)  # logs as he goes, immediately
        self._current_layer.append(entry)
        self.logger.info(
            f"watch: kind={entry.get('kind')} agent={entry.get('agent')} channel={entry.get('channel')}"
        )

        key = (entry.get("agent"), entry.get("channel"))
        kind = entry.get("kind")
        had_open_item = key in self._open_items
        if kind == "warning_entered":
            self._open_items[key] = entry
        elif kind in _CLOSING_KINDS:
            self._open_items.pop(key, None)

        # Slow patterns (module docstring, point 6): "jump" always
        # counts as noticed; "leash_settled" counts only when it just
        # closed a real open item -- that's the "reached soft, never
        # escalated to FAULT" case. A bare "warning_left" (no matching
        # "leash_settled") means the pull escalated to hard leash
        # instead, already handled through the normal escalation chain
        # -- never counted here.
        noticed = kind == "jump" or (kind == "leash_settled" and had_open_item)
        if noticed:
            self._record_noticed(key, entry)

    def open_items(self) -> List[dict]:
        return list(self._open_items.values())

    # --- slow patterns (module docstring, point 6) -----------------------
    def _record_noticed(self, key: Tuple[str, str], entry: dict):
        counts = self._slow_pattern_counts.setdefault(key, deque([0]))
        counts[-1] += 1
        total = sum(counts)
        if total >= self.slow_pattern_threshold and key not in self._slow_pattern_notified:
            self._declare_fresh_pattern(key, entry, total)

    def _declare_fresh_pattern(self, key: Tuple[str, str], entry: dict, total: int):
        agent, channel = key
        note = (
            f"{total} noticed events (jump / un-escalated soft leash) within the last "
            f"{self.slow_pattern_window_layers} ghost-memory layer(s), threshold "
            f"{self.slow_pattern_threshold}"
        )
        flag = {
            "kind": "slow_pattern_declared", "agent": agent, "channel": channel,
            "timestamp": entry.get("timestamp"), "count": total, "note": note,
        }
        self._permanent_log.append(flag)
        self._current_layer.append(flag)
        self.logger.info(f"SLOW PATTERN: {agent}/{channel}: {note}")

        owning_agent = self.owning_agents.get(agent)
        if owning_agent is None:
            self.logger.warning(
                f"{agent}: no owning-agent reference wired in for '{channel}' -- "
                "slow pattern noted but not handed back"
            )
            outcome = "NO_OWNER"
        else:
            outcome = owning_agent.consider_slow_pattern(channel, note)
            self.logger.info(f"{agent}/{channel}: slow pattern handed to owning agent -- outcome={outcome}")

        self._slow_pattern_notified[key] = outcome
        self._slow_pattern_quiet[key] = 0
        self._slow_pattern_history.append({
            "agent": agent, "channel": channel, "timestamp": entry.get("timestamp"),
            "count": total, "outcome": outcome,
        })
        if outcome == "KEEP_HOLDING":
            self._held_patterns[key] = {
                "agent": agent, "channel": channel, "note": note,
                "declared_at": entry.get("timestamp"),
            }

    def _update_slow_pattern_quiet_layers(self):
        """Called from _refresh_layer(), on the layer that's about to
        seal (counts[-1] still holds that layer's final count) --
        before it rolls into a fresh one. A notified key with zero
        noticed events in the layer that just ended extends its quiet
        streak; any activity resets it. Reaching
        slow_pattern_close_quiet_layers closes the pattern."""
        for key in list(self._slow_pattern_notified.keys()):
            counts = self._slow_pattern_counts.get(key)
            sealed_count = counts[-1] if counts else 0
            if sealed_count == 0:
                self._slow_pattern_quiet[key] = self._slow_pattern_quiet.get(key, 0) + 1
            else:
                self._slow_pattern_quiet[key] = 0
            if self._slow_pattern_quiet[key] >= self.slow_pattern_close_quiet_layers:
                self._close_slow_pattern(key)

    def _close_slow_pattern(self, key: Tuple[str, str]):
        agent, channel = key
        self._slow_pattern_notified.pop(key, None)
        self._slow_pattern_quiet.pop(key, None)
        was_held = self._held_patterns.pop(key, None) is not None
        self.logger.info(
            f"{agent}/{channel}: slow pattern closed -- quiet for "
            f"{self.slow_pattern_close_quiet_layers} layer(s)" + (" (was held)" if was_held else "")
        )

    def _roll_slow_pattern_layers(self):
        """Every tracked key's per-layer count deque gets a fresh 0 for
        the layer that's about to start, trimmed to the last
        slow_pattern_window_layers -- same rolling-window idea as
        CHESTER's own ghost memory, just one number per layer instead
        of a list of entries."""
        for counts in self._slow_pattern_counts.values():
            counts.append(0)
            while len(counts) > self.slow_pattern_window_layers:
                counts.popleft()

    def held_patterns(self) -> List[dict]:
        return list(self._held_patterns.values())

    def slow_pattern_history(self) -> List[dict]:
        return list(self._slow_pattern_history)

    # --- the ticking clock: ghost memory refresh + light-flag reminders -
    def tick(self, now_seconds: float):
        """Call once per self-check cycle. Refreshes ghost memory's
        current layer if the refresh period has elapsed, then re-flags
        every still-open item."""
        if self._layer_started_at is None:
            self._layer_started_at = now_seconds
        elif now_seconds - self._layer_started_at >= self.refresh_period_seconds:
            self._refresh_layer()
            self._layer_started_at = now_seconds

        for (agent, channel), entry in self._open_items.items():
            self.logger.info(
                f"light flag (recurring, not an active alert): {agent}/{channel} still open "
                f"since kind={entry.get('kind')} at t={entry.get('timestamp')}"
            )

        for (agent, channel), held in self._held_patterns.items():
            self.logger.info(
                f"light flag (recurring, not an active alert): {agent}/{channel} slow pattern "
                f"still held -- {held['note']}"
            )

    def _refresh_layer(self):
        # Slow patterns (module docstring, point 6): must read the
        # about-to-be-sealed layer's counts BEFORE it rolls into a
        # fresh one -- both below depend on that ordering.
        self._update_slow_pattern_quiet_layers()
        self._roll_slow_pattern_layers()
        self._current_layer = []
        self._layers.append(self._current_layer)
        if len(self._layers) > self.max_layers:
            dropped = self._layers.popleft()
            self.logger.info(
                f"storage-full rule: dropped the oldest ghost layer ({len(dropped)} entries) -- "
                f"already safely in the permanent log"
            )
        elif len(self._layers) == self.max_layers:
            self.logger.warning(
                f"ghost memory nearing full ({len(self._layers)}/{self.max_layers} layers) -- flagged for a human"
            )

    def ghost_memory_layers(self) -> List[List[dict]]:
        return list(self._layers)

    def permanent_log(self) -> List[dict]:
        return list(self._permanent_log)

    # --- end-of-mission/day tidy -----------------------------------------
    def tidy_ghost_memory(self):
        """Removes whatever `is_irrelevant` says doesn't matter any
        more, from the current ghost-memory layers only. The
        permanent log (already written) is never touched."""
        removed = 0
        for layer in self._layers:
            kept = [e for e in layer if not self.is_irrelevant(e)]
            removed += len(layer) - len(kept)
            layer[:] = kept
        self.logger.info(f"end-of-mission tidy: removed {removed} irrelevant entries from ghost memory")

    # --- ignored-agent check (via the orchestrator) -----------------------
    def report_ignored_agent(self, agent: str, responded: bool):
        """An agent ignored CHESTER -- notify the orchestrator, which
        pings that agent (module docstring point 3) to confirm it's
        active, and add a flag to CHESTER's own log either way."""
        result = self.orchestrator.ping_agent(agent, responded)
        flag = {"kind": "ignored_agent_ping", "agent": agent, "outcome": result.outcome}
        self._permanent_log.append(flag)
        self._current_layer.append(flag)
        self.logger.info(f"ignored-agent flag for {agent}: orchestrator says {result.outcome}")
        return result

    # --- heartbeat --------------------------------------------------------
    def on_heartbeat_ping(self, payload: dict):
        """Answers a ping if one ever arrives. The mechanism that
        sends pings in the first place doesn't exist yet (module
        docstring point 4)."""
        self.logger.info("heartbeat ping received -- answering")
        self.bus.publish("chester/heartbeat_response", {"status": "alive"})
