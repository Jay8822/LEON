# sim/fix_and_recover.py
# Added 2026-11-16 -- Jay Pratt + AI (Claude Sonnet 5, Anthropic).
"""Fix-and-recover job ("BUILD THE BACKUP BATTERY SWITCH", Ccode
update.txt, 2026-11-16). Jay's two decisions:

  - Option B with MUTUAL SIGN-OFF: GRACIE proposes a pre-approved fix,
    and BOTH GRACIE and EDEN must sign off before it's carried out.
    Both sign off again once it's fixed (standard release).
  - Back to normal running after release, but with a RE-CHECK after a
    set time (Jay's "questioning instructions" rule).

SIM-ONLY STAND-IN, lives here not in agents/ -- same discipline as
sim/standard_release.py/sim/expected_cause_confirmation.py/sim/
human_signoff.py: never touches GracieAgent/EdenAgent beyond calling
what they already expose (gracie._last_readings, eden.fault_class_
table, eden.confirm_settled() -- all already public). Jay's concrete
example is the only fault this round that ever actually needs it:
dying_battery (battery_voltage) is the one planted fault that never
naturally recovers -- sim/fault_injection.py's own module docstring
says its decay "HOLDS the low value permanently" -- so without a fix,
EDEN just holds forever (HANDOVER.md's backlog item 1, now resolved).

Jay's flow, as built, in order:
  1. GRACIE flags a non-boom fault (FAULT-level, the latch itself --
     not a merely-logged WARNING; boom faults keep the existing
     four-way, not this). EDEN already holds/reacts as today -- this
     file changes nothing about that reaction.
  2. GRACIE proposes the fix her own latch implies is live. MUTUAL
     sign-off: GRACIE's own side is simply her latch itself (she's
     already reporting the fault as real this cycle -- that IS her
     agreement a fix is warranted, same "asking is implicit in the
     tick firing at all" reasoning sim/standard_release.py's own step
     2 already uses for GRACIE's side of ITS ask). EDEN's side is the
     two checks Jay named: the fix is on sim/blueprint.py's FIX_LIST
     for THIS fault's kind, AND the current reading still fails
     eden.confirm_settled() (genuinely still faulty, not a stale latch
     left over from something else -- the same value-vs-bounds check
     EDEN already uses for standard release, read the other way).
  3. Signed off -> "the switch happens." SIM STAND-IN, since no power
     agent exists yet: from this tick on, the channel's readings come
     from a caller-supplied RECOVERED series (the clean, no-fault-ever
     timeline, for the real run) instead of the faulted one --
     recovered_value() below, read by sim/run_sim_test.py's per-tick
     loop when building each cycle's readings. Nothing is mutated in
     place (the faulted-values dict sim/run_sim_test.py reuses for
     both the without/with_expected_causes runs stays untouched) --
     the override lives entirely in this tracker's own state.
  4. Fix fails (e.g. the backup is also dying): checked IMMEDIATELY
     against the recovered series' own value the moment the switch
     happens -- not a new invented timeout, since this sim already
     knows (ground-truth stand-in, same precedent as every other
     tracker here) exactly what the recovered series will read.
     Logged "fix_failed_passed_to_human"; stays held, same terminal,
     no-further-automation "passed to a human" convention
     EscalationOrchestrator's own _handle_signoff_gap() already uses
     for a major fault with no override path. Never retried. Not
     exercised by the real run (the real recovered series, clean_
     values, is always healthy) -- proven as a sim variant instead
     (fix_and_recover_test.py), a deliberately-still-bad recovered
     series standing in for "the backup is dying too."
  5. Fix works -> recovery REUSES sim/standard_release.py UNCHANGED:
     once the override makes the readings genuinely settle, her
     existing settle-time-then-confirm-then-clear_fault path releases
     the channel exactly as it already does for any other settled
     fault. This file's only job here is to notice the release (the
     channel's latch going back to NOMINAL while it's one we're
     managing) and start the re-check clock.
  6. Re-check: recheck_time_seconds after release (a required
     constructor parameter, no default -- same "ChannelRule is shared
     by every caller, only this sim-only class needs this value"
     reasoning as every other sim-only tracker's own timing parameter;
     the real run reuses CHESTER_REFRESH_PERIOD_SECONDS, see
     sim/run_sim_test.py, same scale and justification already used
     for HUMAN_RESPONSE_DELAY_SECONDS -- a sim-only "how often someone
     actually checks in" delay, not a new invented number), the fixed
     channel is checked again: still NOMINAL -> "recheck_passed";
     re-faulted -> "recheck_refaulted" (the flag itself is already
     back up by then, automatically, via GRACIE's own ordinary
     re-latching on the next bad reading -- nothing new needed for
     that half). ANY OTHER channel's fresh FAULT during that same
     window is logged "possibly_caused_by_fix", for review only -- an
     observation, never an action.
  7. Orchestrator: ghost only (as already established for the EDEN
     fault-clearing job's own addendum). This file does not call the
     ghost directly -- same separation of concerns sim/human_signoff.py
     already uses for its own BOOM releases: the tracker only exposes
     WHAT happened each tick (`released_this_tick`, `fix_checks_this_
     tick`, both reset every tick() call), and sim/run_sim_test.py's
     own loop is the one that calls GhostModeHarness.ghost_check_
     release()/ghost_check_fix() -- keeping every ghost-mode call
     centralised in one place, not scattered into each tracker that
     changes real state.

Every question and answer is logged (Jay's own rule), once per
transition, same "log the transition, not the steady state" convention
every other sim-only tracker here already follows.
"""
from agents.escalation_orchestrator import FaultClass


class FixAndRecover:
    def __init__(self, gracie, eden, faults, fix_list, recovered_values, recheck_time_seconds):
        self.gracie = gracie
        self.eden = eden
        self.faults = faults
        self.fix_list = fix_list
        self.recovered_values = recovered_values  # {channel: [v0, v1, ...]}, full-length series
        self.recheck_time_seconds = recheck_time_seconds
        self._on_backup = set()          # channels permanently switched to the recovered series
        self._awaiting_release = set()   # on backup, still latched, waiting for StandardRelease
        self._failed = set()             # fix attempted and failed -- terminal, never retried
        self._decided_faults = set()     # fault "name"s already proposed+resolved (approved or refused)
        self._recheck_window = {}        # channel -> (release_second_offset, deadline_second_offset)
        self._prev_severity = {}         # channel -> last-seen severity, for "new flag" edge-detection
        self._question_log = []
        self.released_this_tick = []     # (channel, value) released by THIS tick() call
        self.fix_checks_this_tick = []   # dicts, the fix decision(s) made by THIS tick() call

    def question_log(self):
        """Every ask/outcome, in order -- read-only copy, same
        convention as the other sim-only trackers this project uses."""
        return list(self._question_log)

    def recovered_value(self, channel, sample_index):
        """None if `channel` isn't on the recovered series -- the
        caller (sim/run_sim_test.py) should use the normal (possibly
        faulted) value instead. Once switched, PERMANENT (`_on_backup`
        is never emptied): "the switch happens" is a one-time, lasting
        action, same as a real battery switch would be -- even in the
        fix-FAILED variant, the channel stays on the (still-bad)
        recovered series rather than switching back to the original
        fault, matching "the backup is dying too," not "the backup
        never got used.\""""
        if channel not in self._on_backup:
            return None
        series = self.recovered_values.get(channel)
        if series is None:
            return None
        return series[sample_index]

    def _fault_for_channel(self, channel, second_offset):
        """The most-recently-STARTED fault assigned to this channel
        (by start_s <= second_offset) -- deliberately NOT the strict
        start_s<=t<end_s "still live" window sim/standard_release.py
        and sim/human_signoff.py already use for their own safety
        checks. A fault whose injected EFFECT outlives its own stated
        end_s (dying_battery's decay HOLDS forever past its nominal
        window -- sim/fault_injection.py's module docstring) is still,
        truthfully, the fault responsible for this channel's latch,
        long after end_s. This answers "which fault is this" (for the
        fix-list lookup) -- a different, more lenient question than
        "is it still live" (what the strict check below is for)."""
        candidates = [
            f for f in self.faults
            if channel in f["channel"].split(",") and f["start_s"] <= second_offset
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda f: f["start_s"])

    def _ground_truth_still_live(self, channel, second_offset):
        """Strict start_s<=t<end_s -- the SAME check sim/standard_
        release.py/sim/human_signoff.py already use, duplicated rather
        than imported (same "each sim-only tracker stays
        self-contained" precedent those two files already state).
        Used ONLY to report `fault_still_live` for the orchestrator
        ghost's own independent view (GhostModeHarness.ghost_check_fix)
        -- the real mutual sign-off itself uses a VALUE-based check
        instead (eden.confirm_settled), on purpose, so the two can
        genuinely differ; see that method's own docstring."""
        for f in self.faults:
            if channel in f["channel"].split(",") and f["start_s"] <= second_offset < f["end_s"]:
                return True
        return False

    def _log(self, channel, outcome, second_offset, **extra):
        entry = {"second_offset": second_offset, "channel": channel, "outcome": outcome}
        entry.update(extra)
        self._question_log.append(entry)
        return entry

    def tick(self, second_offset):
        """Call once per cycle, after GRACIE has processed this
        cycle's readings AND after sim/standard_release.py's own
        tick() -- this reads its release (gracie._last_readings going
        back to NOMINAL) in the same cycle it happens, same ordering
        requirement every sim-only tracker here already has."""
        self.released_this_tick = []
        self.fix_checks_this_tick = []
        self._tick_recheck_windows(second_offset)
        self._tick_releases(second_offset)
        self._tick_new_proposals(second_offset)

    def _tick_recheck_windows(self, second_offset):
        for channel, (_start, deadline) in list(self._recheck_window.items()):
            severity = self.gracie._last_readings.get(channel, {}).get("severity", "NOMINAL")
            if severity == "FAULT":
                self._log(channel, "recheck_refaulted", second_offset)
                self._recheck_window.pop(channel, None)
                continue
            for other, last in self.gracie._last_readings.items():
                if other == channel:
                    continue
                prev = self._prev_severity.get(other, "NOMINAL")
                if last["severity"] == "FAULT" and prev != "FAULT":
                    self._log(channel, "possibly_caused_by_fix", second_offset, other_channel=other)
            if second_offset >= deadline:
                self._log(channel, "recheck_passed", second_offset)
                self._recheck_window.pop(channel, None)
        # One snapshot per tick, shared by every open window above (not
        # one per window) -- cheap, and an edge is an edge regardless
        # of how many windows happen to be open at once.
        for ch, last in self.gracie._last_readings.items():
            self._prev_severity[ch] = last["severity"]

    def _tick_releases(self, second_offset):
        for channel in list(self._awaiting_release):
            last = self.gracie._last_readings.get(channel)
            if last is None or last["severity"] != "NOMINAL":
                continue  # still waiting on StandardRelease's own settle-and-confirm
            self.released_this_tick.append((channel, last["value"]))
            self._log(channel, "released", second_offset)
            self._awaiting_release.discard(channel)
            self._recheck_window[channel] = (second_offset, second_offset + self.recheck_time_seconds)

    def _tick_new_proposals(self, second_offset):
        for channel, last in list(self.gracie._last_readings.items()):
            if channel in self._on_backup or channel in self._failed:
                continue  # already decided (fixed, awaiting/past release, or a terminal failure) -- never re-propose
            if last["severity"] != "FAULT":
                continue  # a merely-logged WARNING never reaches a fix proposal -- only a real, flagged latch does
            sense = last.get("causing_sense")
            fault_class = self.eden.fault_class_table.get(channel, {}).get(sense) if sense is not None else None
            if fault_class is None:
                fault_class = FaultClass.MAJOR
            if fault_class == FaultClass.BOOM:
                continue  # boom faults go through the existing four-way sign-off, not this mechanism
            fault = self._fault_for_channel(channel, second_offset)
            if fault is None:
                continue  # latched for a reason with no ground-truth fault behind it -- nothing to propose a fix for
            if fault["name"] in self._decided_faults:
                continue  # already proposed+resolved for this exact fault instance
            self._propose_and_signoff(channel, fault, last["value"], second_offset)

    def _propose_and_signoff(self, channel, fault, value, second_offset):
        self._log(channel, "proposed", second_offset, fault=fault["name"])
        fix_name = self.fix_list.get(fault["kind"])
        if fix_name is None:
            self._log(channel, "refused_not_on_list", second_offset, fault=fault["name"])
            self._decided_faults.add(fault["name"])
            return

        readings_match = not self.eden.confirm_settled(channel, value)
        fault_still_live = self._ground_truth_still_live(channel, second_offset)
        self.fix_checks_this_tick.append({
            "channel": channel, "value": value,
            "fault_still_live": fault_still_live, "real_approved": readings_match,
        })

        if not readings_match:
            self._log(channel, "refused_readings_dont_match", second_offset, fault=fault["name"], fix=fix_name)
            self._decided_faults.add(fault["name"])
            return

        self._log(channel, "signed_off", second_offset, fault=fault["name"], fix=fix_name)
        self._decided_faults.add(fault["name"])
        self._apply_fix(channel, fix_name, second_offset)

    def _apply_fix(self, channel, fix_name, second_offset):
        self._on_backup.add(channel)
        sample_index = int(second_offset)
        series = self.recovered_values.get(channel)
        recovered_now = series[sample_index] if series is not None else None
        fix_worked = recovered_now is not None and self.eden.confirm_settled(channel, recovered_now)
        if fix_worked:
            self._log(channel, "fix_applied", second_offset, fix=fix_name)
            self._awaiting_release.add(channel)
        else:
            self._log(channel, "fix_failed_passed_to_human", second_offset, fix=fix_name)
            self._failed.add(channel)
