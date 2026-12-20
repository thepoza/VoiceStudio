# POZA AUDIO — Phase 3 test report

Branch `feature/poza-audio-production` (fork thepoza/voicestudio). Not merged, not published.
Final results: `verification/results/REPORT-20261219-233758.json` (commit 9f3c850, code 84416a1).

## Machine

Windows 10, Intel 4-core / 8-thread, 15.9 GB RAM, GTX 1050 4 GB (unused: CPU only).
VoiceStudio 0.6.2-beta.1 dev copy on port 3910. Engines: Supertonic-3 (brand voices),
KittenTTS (fallback). Subtitle check: faster-whisper base.en on CPU (MIT, accepted 2026-12-20).

## Results (final run, fresh renders)

| Case | Brand / engine | Words | Audio | Time to make | Speed (work ÷ audio) | WAV loudness | True peak | Subtitles |
|---|---|---|---|---|---|---|---|---|
| Short | Soccer Attitude / Supertonic-3 | 53 | 15.9 s | 23.5 s | 1.48 | −14.2 LUFS | −2.0 dBTP | verified, 7 cues |
| Short, fallback | Soccer Attitude / KittenTTS | 53 | 21.2 s | 32.5 s | 1.53 | −14.1 LUFS | −2.0 dBTP | verified, 7 cues |
| Medium | Ascend / Supertonic-3 | 319 | 1 min 56 s | 1 min 44 s | 0.89 | −16.2 LUFS | −2.0 dBTP | verified, 36 cues |
| Long | Liberia Unchained / Supertonic-3 | ~1,600 | 8 min 0 s | 7 min 23 s | 0.92 | −16.1 LUFS | −2.0 dBTP | verified, 160 cues |
| First Read (test, re-checked) | POZA Digital news presenter | — | 4 min 31 s | — | — | −16.1 LUFS | ≤ −1 dBTP | verified, 97 cues |

- Every WAV, MP3 and M4A export was measured after encoding and was in spec (target ±1 LU,
  never above −1 dBTP). Short-form presets −14 LUFS, everything else −16 LUFS.
- Short scripts carry a fixed start-up cost, so they take longer than real time; scripts over a
  minute render faster than real time on this CPU.
- The long test script produces 8 minutes of audio (not the 11 originally estimated).

## Memory

| Case | Engine peak | Lowest free RAM |
|---|---|---|
| Short | 2.6 GB | 3.8 GB |
| Short fallback | 2.2 GB | 4.0 GB |
| Medium | 3.3 GB | 3.4 GB |
| Long | 3.8 GB | 2.5 GB |

An earlier run (with browser tabs open and the engine running for hours) stopped safely when free
RAM fell to 0.8 GB: POZA AUDIO refused to start the next job, kept everything done, and resumed
after the engine was restarted. Advice in the user guide: start the engine fresh before long jobs.

## Recovery and safeguards — 7/7 passed

| Check | Result |
|---|---|
| Cancel, then resume | resumed to a complete revision 1 |
| Pause, then resume | paused after section 1, finished on resume |
| Regenerate one section | section 2 re-rendered in 52 s; revision 2 written, revision 1 untouched |
| Engine stopped | clear message telling you how to start it |
| Non-commercial model | OmniVoice refused (CC-BY-NC) |
| Draft and news gates | a DRAFT and an unverified civic script were both refused |
| Disk floor | refused when free space is below the floor |

## Automated tests

54/54 pass (44 POZA AUDIO, 10 voice library), on the PC and in the cloud. They cover ingest of
TXT/MD/SRT (including Windows line endings), write-once outputs, licence and editorial gates,
queue recovery, First Read drafting, the MCP tools and every subtitle-checker bug found below.

## Subtitle timing check

Cue text always comes from the approved script; timing comes from the audio. Each master is then
checked three ways: structure (overlaps, line length ≤ 42, reading speed), speech energy at every
cue edge next to a pause, and the speech recogniser's word timings. A cue the full transcription
skips is re-listened to on its own before it is flagged.

Final re-check of earlier productions (no audio changed): First Read, both shorts, medium and long
all verified; worst cue-start error 0.07 s, no cue ending before its speech.

**Negative control** (deliberately broken SRTs, on commit f3419bb): every whole-file shift
(+0.2, +0.4, −0.4, +1.0 s) and 1% drift was rejected. The re-listen step correctly rejects cues
moved 3 s. **Known limit:** one split in the middle of a sentence moved by up to about 0.6 s can
pass (0.3 s mostly missed, 0.6 s partly caught, 1.0 s mostly caught).

## Bugs found during testing and fixed

1. Windows line endings broke the script-approval checksum → newlines normalised, test added.
2. The recogniser was not pinned for the main backend (every check returned "model missing") → pinned in `start-backend.sh`.
3. Subtitle lines of 43 characters → cues are split until every line fits 42.
4. Checking model needed a licence acceptance → accepted by you; error codes now shown in the reason.
5. False "unverified" from repeated passages and early word starts → local matching plus energy edge checks.
6. Split points snapping to the wrong common word → whole-sentence alignment, moves only for tight pairs, never creating too-short or too-fast cues.
7. Cues the full transcription skipped flagged as wrong → re-listen to the cue alone.
8. A failure in one verification case lost the whole run → each check isolated, report saved after every step.
9. The "engine not running" message named the Phase 2 start script, which lacks the subtitle recogniser → now names `poza/production/start-backend.sh`.

## Not covered by these tests

- How the voices sound, and pronunciation quality: that is your listening judgement.
- Liberian pronunciations other than the three you approved are still drafts.
- Batch runs of many scripts were tested in unit tests only, not at volume on the PC.
- No GPU acceleration (the GTX 1050 is too small for these engines).

## Open items

See `OPEN-ITEMS.md`: the subtitle mid-sentence limit and the Smart Fit dubbing bug stay open.

## Disk

About 1.8 GB of test audio is in `09-OUTPUT\audio`; about 18 GB free on C:. Nothing was deleted.
