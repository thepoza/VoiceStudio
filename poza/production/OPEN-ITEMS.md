# POZA AUDIO — open items at checkpoint poza-audio-production-v1.0

Phase 3 was approved by the owner on 2026-12-20 after listening to the test audio.
These items stay open on purpose. Close one only with a fix and a regression test.

## 1. Subtitle timing: mid-sentence splits (open, improvement)

**Limit.** The subtitle check catches whole-file shifts, drift, and any cue edge that meets a
pause. A single cue break in the middle of a sentence that is up to about 0.6 s off can pass as
verified (negative control on f3419bb: 0.3 s mostly missed, 0.6 s partly caught, 1.0 s mostly
caught). See TEST-REPORT.md → Subtitle timing check.

**Workaround.** Skim mid-sentence cue changes before an important upload; use the newest
`master/<name>.subtitle-check-<time>.srt`.

**Ideas for improvement**
- Avoid mid-sentence splits where possible: break long sentences at commas or clause boundaries
  and render each part as its own utterance, so every cue edge meets a measured pause.
- Use per-word timing from a forced aligner instead of the recogniser's word starts.
- Repeat the shift/drift negative control after any checker change and record it here.

## 2. Smart Fit dubbing export ends before its audio (VoiceStudio core, open)

Kept as found in Phase 1; not touched by Phase 3 (POZA AUDIO does not use dubbing or change the
VoiceStudio core). Full record: `poza/test-failures/SMART-FIT-DUB.md`.

## 3. Other follow-ups

- Re-register the `poza-audio` MCP server to `poza/production/mcp_server.py` (USER-GUIDE §2).
- Liberian pronunciations other than Weah/Wiah, Gbarpolu and Gbarnga are drafts awaiting approval
  (owner's own voice recordings planned).
- Batch runs were tested in unit tests only, not at volume on the PC.
