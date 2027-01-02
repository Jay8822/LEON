# LEON: Assumptions list

An assumption is something that must be true for the design to work, that the design never checks. Found by red-teaming each component: how would I break it, and what was it relying on? First pass completed 22 October 2026; CHESTER section (A66–A73) added 24 October 2026; Ageing section (A74–A76) added 25 October 2026; Blueprint and noise section (A77–A82) added 26–28 October 2026; Timing and ordering section (A83) added 28 October 2026, A84 added 5–6 November 2026, A85 added 9 November 2026; Fix-and-recover (A86) and Sign-off availability (A87) added mid-November 2026; Slow patterns section (A88–A89) added 31 December 2026 (Job 6); Boom-release settled check (A90) added 1 January 2027 (BUILD QUEUE ROUND 2, R2B). Not exhaustive; verification partners are expected to add more.

[key] marks the most important. "Answer" is the design response, where one exists. "Open" means not yet answered.

## GRACIE
- A1. Thresholds are set correctly for the real hardware. Open: needs hardware data.
- A2. Every reading is a sensible, physically possible number. Answer: the rule book defines normal; anything outside it is abnormal.
- A3. Sensors tell the truth. Answer: cross-referencing against other agents.
- A4. [key] A failed component fails obviously. The dangerous case is a sensor stuck at a normal-looking value. Partly answered by cross-referencing. Open.
- A5. All agents agree what time it is, so logs line up. Open: system-wide time sync.
- A6. Logging never fails. Open.
- A7. [key] Context from other agents is accurate; one wrong agent could switch off another's alarm. Answer: rule-book checks and questioning.
- A8. When EDEN confirms a fix, it is real. Answer: sign-off rules.

## EDEN
- A9. An agent's report doesn't contradict itself. Answer: a clash is itself a fault.
- A10. EDEN can tell when two reports are the same fault. Open.
- A11. The orchestrator's filtering holds under load. Answer: deep health sweep.
- A12. [key] The raising agent is working properly. Answer: loop detection; challenge mechanism.
- A13. A fault withdrawn as fixed really is fixed. Answer: EDEN confirms all fixes.
- A14. Every raised fault gets dealt with. Answer: timeout floor; light flags.
- A15. EDEN's copies of the rule books are up to date. Open.
- A16. [key] EDEN herself is right. Answer: agents can challenge EDEN.
- A17. The rule books themselves are correct. Answer: rule books are the most-updated part; partners and testing.

## Orchestrator
- A18. It keeps up at peak load and nothing drops out unseen. Open.
- A19. [key] A stream of small faults really is small faults. Answer: deep health sweep.
- A20. Major faults are rare enough for priority to mean something. Open.
- A21. Only genuine critical faults use the bypass, and the bypass note always arrives. Partly answered: a fault-class gate now exists and is tested (`EscalationOrchestrator.bypass()`, build-queue Job 3, safety-case C6) — only MAJOR/BOOM may bypass, NON-URGENT is refused. Still assumes the caller's claimed fault class is itself correct (a different agent's job, not checked here), and the note's delivery depends on real-agent wiring that doesn't exist yet (no current agent produces a bypass). Open on both counts.
- A22. The orchestrator is the only route to EDEN, apart from the official bypasses. Open.
- A23. Only legitimate sources can instruct it. Answer: same rules for everybody.
- A24. Its hardware gets stable power. Answer: always-on components get first claim on power.
- A25. [key] The orchestrator itself never fails. Answer: orchestrator-failure rule; heartbeat.

## ETHAN
- A26. He can tell a real spike from a jittery sensor, at millisecond speed. Open.
- A27. [key] LUNAE's instructions are right. Answer: questioning; speed matching.
- A28. A partial thruster failure is caught before it becomes a spin. Open.
- A29. Engines can be shut down mid-cruise safely and restart reliably. Open: hardware.
- A30. [key] A human is available when ETHAN needs one. Answer: no-human fallback; boom faults wait in safe mode.
- A31. Only sensible commands reach him. Answer: questioning.
- A32. A wobbling throttle is spotted as abnormal. Answer: rule book.
- A33. Fuel readings are accurate. Open.
- A34. [key] Pressure sensors are reliable enough to act on in milliseconds. Answer: possible boom means safe mode; false shutdowns accepted.

## LUNAE
- A35. [key] She locks onto the right stars. Answer: three-case position scan.
- A36. She knows when she's lost her bearings, and recalibrates fast. Open: the ship flies blind meanwhile.
- A37. She can tell whether a fault elsewhere came from her instruction. Open.
- A38. Holds and safe modes only happen for real reasons. Open.
- A39. [key] Holding at the current position is achievable; nothing stays still in space. Answer: safe mode stays near position without wasting fuel; Hold lasts per instruction.

## HALIA
- A40. Her limits are enforced from outside her. Answer: the SystemCoordinator is the gatekeeper.
- A41. She understands what the crew actually meant. Open.
- A42. The person instructing her is really crew or ground control. Answer: video and identity checks.
- A43. [key] What she says is accurate; AI can invent numbers. Answer: on-screen data comes straight from the agent.
- A44. [key] The bridge is her only way out; logs could be a back door. Answer: her system is completely separate.
- A45. Requests reach the right agent, and she notices a mismatched answer. Open.

## SystemCoordinator
- A46. It can tell a real request from a fake. Answer: both the crew's request and the rules must agree.
- A47. Two simultaneous requests can't both get through. Partly answered: each request gets its own one-time code, and a spent code can never be reused, so one crossing can never ride on another's authorisation. Open: real concurrent dispatch is untested — this bus is single-threaded and synchronous, so two requests are never actually simultaneous here.
- A48. The door always closes. Answer: stuck crossings are forced closed.
- A49. Every crossing goes through every check. Partly answered: `send_command()` now validates the bridge is unlocked, the code is known, unspent, and matches the authorised system/command/parameters before it is let through — built and tested. Open: the checks are only this shape (code validity), not a rule-book-style content check on the request itself (A46).
- A50. [key] It has no AI in it, and HALIA can't influence it. Design principle.
- A51. [key] It fails shut. Answer: fail-shut rule.
- A52. [key] The green chirp means everything really is fine. Answer: heartbeat.

## Bus
- A53. [key] Messages arrive undamaged. Answer: received checked against sent.
- A54. Messages arrive in the order sent. Open.
- A55. Every message arrives within a known maximum time. Open.
- A56. Failing connections fail cleanly, not intermittently. Open.
- A57. [key] One broken wire doesn't take down the whole bus. Answer: separate physical bypass; safe mode.

## Environment
- A58. The environment stays within the ship's design limits. Answer: set per craft.
- A59. [key] Radiation affects only what agents measure, not the agents themselves. Answer: existing checks catch an agent behaving oddly; chip hardening is later hardware work.
- A60. The safety system always has power. Answer: power priority.
- A61. Environment assumptions are set per craft and mission, tested against best and worst cases.

## Humans
- A62. [key] What humans enter is correct; wrong-but-believable entries pass rule checks (e.g. the Mars Climate Orbiter units mix-up, 1999). Answer: units on every number; questioning.
- A63. A wrong human instruction gets questioned. Answer: yes, same as any agent.
- A64. [key] Humans respond and take notice; too many alerts get ignored. Answer: light flags keep minor items quiet.
- A65. The manual override is used sensibly. Answer: post-override rerun.

## CHESTER
- A66. [key] CHESTER's memory survives a restart. Answer: he logs as he goes, plus ghost memory (see SPEC).
- A67. When he comes back, he accounts for the time he was off. Answer: ghost memory and his own log let him pick up where he left off.
- A68. He keeps track of everything at peak, and never silently drops an item when full. Answer: storage-full rule (see SPEC).
- A69. [key] Agents act on what he tells them. Answer: if an agent ignores him, he notifies the orchestrator, which pings that agent to confirm it's active; a flag is added to CHESTER's log.
- A70. He tells the right agent; relies on the rule book's ownership map being correct. Open.
- A71. The message itself is right, with no mix-up between tracked items. Answer: everything and everybody is treated the same, so the receiving agent checks and questions his messages like any other.
- A72. His clock is right; every timer depends on it. Open: system-wide time sync, linked to A5.
- A73. [key] He can't be used as a back door: he sees everything, so his messages are information only, never instructions. Design principle.

## Ageing and long missions
- A74. Published ageing rates for a kind of part apply to this craft. Open: ageing depends on orbit, design and size, so rates are set per craft in the rule book.
- A75. [key] A slow real fault isn't mistaken for ageing and absorbed into the new "normal" (the boiling-frog problem). Answer: rule-book updates need human sign-off, the historical baseline is kept, and accelerating ageing is flagged.
- A76. [key] A channel already latched on a false fault can still reveal a new, real fault. Open, and now confirmed rather than suspected: checked directly in the ESA-ADB run (not just inferred from counts), 13 of 17 Anomaly events STRICT's level sense missed were already latched on a confirmed false alarm the moment the anomaly began, almost all of it on two channels (channel_43, channel_45). SPEC.md's new "new crossing while already latched" rule (GRACIE section) makes the second crossing visible in the log when this happens; it does not change latching or release, so the masking itself is unchanged, only its visibility.

## Blueprint and noise
- A77. [key] The blueprint is correct and complete for this craft. Open: it comes from the builders; a wrong blueprint misleads every agent.
- A78. [key] The noise filter never hides a real fault. Answer: it filters only what the blueprint explains, logs everything filtered, raw data kept.
- A79. Interference relationships in the blueprint stay true over the mission (they can change as parts age). Open.
- A80. [key] The checklist covers the real causes; an unlisted cause would be missed. Open.
- A81. [key] The blueprint's stated minimum normal noise is correct for each sensor. Open: too tight falsely flags a healthy sensor as stuck; too loose misses a real stuck one.
- A82. The blueprint's stated expected-kick size, direction and duration (with tolerance) are correct for each event. Open: extends A77's general blueprint-correctness assumption to the specific numbers expected-cause matching now depends on, which it didn't before.

## Timing and ordering
- A83. [key] Each sense's stated fault class (major, non-urgent or boom) is correct for that sensor. Open: misclassifying a real major or boom fault as non-urgent would leave the craft running when it shouldn't; the reverse wastes a safe-mode stop on nothing serious.
- A84. [key] Successive readings for a channel arrive with non-decreasing timestamps -- GRACIE's windowed-slope logic (leash) depends on this to evict old samples correctly. Found broken in real data, not just theoretical: a full scan of every monitored channel in both ESA-ADB missions found backward timestamp jumps on all 105 of them. Every jump lands on the EU's "last Sunday of March" daylight-saving date, once per year of that mission's span (Mission1: 14 jumps/channel, 2000-2013; Mission2: 4/channel, 2000-2003), and the dates are identical across different channels -- one mission-wide clock artifact, not independent per-channel noise. Measured directly against agents/gracie.py (not just reasoned from code): during the jump, the leash window's two-pointer eviction stalled -- it assumes monotonic time -- so the window grew instead of shrinking and sat out of time order for roughly leash_window_seconds worth of readings afterward. The C++ port's fixed-capacity ring buffer (sized for the monotonic case) overflowed on exactly this pattern (channel_64/65, job 5); Python's unbounded deque just kept growing instead. Answer, 6 November 2026: now checked by GRACIE before any sense uses a new timestamp -- a reading earlier than the channel's last one is flagged (its own fault class, escalating to a second one after N occurrences within T seconds, both rule-book values with no defaults), and every time-dependent sense (leash, Stillness, jump) resets and restarts from that reading. Ported to the C++ core too; both sides proven to agree on channel_64/65, the two real channels with this problem (job 5, all 4 channels now pass where 2 previously diverged). See SPEC.md's GRACIE section, "Clock health".
- A85. [key] The owning agent EDEN asks to confirm an excused boom-channel reading answers truthfully. Open: a lying or malfunctioning owning agent would let a real boom fault through as "confirmed", the opposite failure to the one this whole mechanism exists to catch. Not tested this round -- the sim's own stand-in (`sim/expected_cause_confirmation.py`) checks the SAME ground truth (sim/craft.py's EVENT_SCHEDULE) GRACIE's own excusal is built from, so it always agrees in a real run; a deliberately wrong-answering variant is explicitly deferred, same choice already made for the simulated human's own sign-off (`sim/human_signoff.py`'s own module docstring names this for a later round). Both "unknown owner" and "ground truth disagrees past the confirmation window" are proven by unit test instead, on fabricated scenarios the real run doesn't produce naturally. See SPEC.md's EDEN section, "Expected readings on boom channels".

## Fix-and-recover
- A86. [key] The backup is healthy until shown otherwise -- a fix is carried out trusting that switching to it will actually work, same as a real crew would have no way to know in advance whether a backup battery is itself failing. Open: a backup that's ALSO degrading would need its own health check before being trusted, which doesn't exist. Checked by unit test, not by the real 50-seed run -- the sim's own stand-in (`sim/fix_and_recover.py`) uses a known-healthy recovered series for the real scenario, so the "backup is also bad" case is proven only as a deliberate sim variant (`sim/fix_and_recover_test.py`'s `test_fix_fails_when_the_backup_is_also_bad`), same "fabricated case the real run doesn't produce" pattern as A85 above. See SPEC.md's "Fix-and-recover" section.

## Sign-off availability
- A87. [key] Each sign-off party's own heartbeat window is set correctly for real comms reality (especially HUMAN's -- mission comms delay). Open: too short falsely safe-modes over a merely slow-but-present party; too long leaves a genuinely unavailable party running unnoticed for longer than SPEC.md intends. Checked by unit test only (`agents/escalation_orchestrator_test.py`, `sim/human_signoff_test.py`), not by the real 50-seed run -- no `fault_injection.py` scenario makes a real party genuinely non-responding, so the real run never exercises this path either way, same "fabricated case the real run doesn't produce" pattern as A85/A86 above. See SPEC.md's Sign-off rules, last row.

## Slow patterns
- A88. [key] `slow_pattern_threshold`/`slow_pattern_window_layers`/`slow_pattern_close_quiet_layers` are set correctly for the real craft. Open, same shape as A1/A83/A87: too low over-triggers on ordinary, harmless repetition (noise, not a pattern worth a human's attention); too high lets a real sustained "noticed, never flagged" channel sit unnoticed for longer than intended -- or never reach threshold at all before the mission ends. Every value used so far (`main.py`, `sim/run_sim_test.py`, the ESA-ADB rerun) is a clearly-labelled placeholder or sim fixture, not real craft data (Jay's own answer, Job 6, 2026-12-31: "the real value comes from real craft data later").
- A89. The owning agent answers `consider_slow_pattern()` truthfully, from its OWN real, current verdict, not a stale or wrong one. A lying or stale-state agent would make CHESTER's "keep holding" meaningless -- the exact silent-continuation failure the mechanism exists to prevent. Open, but narrows to an existing question rather than a new one: GRACIE's own answer is a direct read of `latched_severity` at the moment CHESTER asks, so for her this is the same "is the agent itself right" question as A16/A75, not independently re-checked here.

## Boom-release settled check
- A90. [key] On a real craft, boom release needs a genuine settled-value (or owning-agent-confirmed) check, not a "is the fault still live" ground-truth oracle -- flagged by R2 (1 January 2027), built same day (R2B). The sim's four-way sign-off decides release from `fault_injection.py`'s own planted-fault windows -- omniscient, sim-only ground truth a real craft will never have. `HumanSignoff` (`sim/human_signoff.py`) now additionally requires `eden.confirm_settled()` to read True continuously for `settle_time_seconds` before actually releasing, same check Standard release already uses -- but this only moves the assumption, not removes it: it now rests on `confirm_settled()`'s own bounds (EDEN's copy of GRACIE's level bounds) being the right real-hardware stand-in for "has this channel genuinely recovered," same open question A81 already raises about the blueprint's stated bounds generally, narrowed here to the one channel (`engine_bay_temp`) that can ever go through this path. Open: bounds set too tight would hold a genuinely recovered craft in SAFE_MODE longer than needed; too loose would release while the channel is still drifting. See SPEC.md's "Four-way sign-off" section.