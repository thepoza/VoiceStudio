# POZA AUDIO user guide

POZA AUDIO turns scripts into finished brand voiceovers on your PC. It uses the five brand
voices from the voice library and runs through VoiceStudio. Nothing leaves your computer.

## 1. Start it

1. Open **Git Bash** in `C:\POZA-DIGITAL\VoiceStudio-dev`.
2. Start the voice engine and leave the window open:
   `bash poza/production/start-backend.sh`
   It is ready when `http://127.0.0.1:3910/health` says `ok` (about a minute).
3. Ask Claude, or use the command line (section 7).

Before a long job (over about 5 minutes of audio) start the engine fresh and close spare
browser tabs: the engine uses up to about 4 GB of memory, and POZA AUDIO pauses safely if free
memory drops below 1.5 GB.

To stop, press **Ctrl+C** in that window. If a production is rendering, every finished section
is already saved; run it again later and it continues where it stopped.

## 2. Ask Claude

Claude uses the `poza-audio` MCP server. It replaces the Phase 2 voice-library server of the
same name; register it once from `C:\POZA-DIGITAL\VoiceStudio-dev` in Git Bash:

```bash
claude mcp remove poza-audio
claude mcp add poza-audio -- "$PWD/.venv/Scripts/python" "$PWD/poza/production/mcp_server.py"
```

Examples:

| You say | What happens |
|---|---|
| "Generate a Soccer Attitude voiceover from this script: …" | NARRATE: your words exactly, no rewriting. Renders straight away. |
| "Generate a five-minute Ascend devotional about patience." | DRAFT: Claude writes about 5 minutes of script, shows it with a time estimate, and waits. Say "approved" to render. |
| "Produce three CRIXWORKS commercial voiceover variations." | Claude drafts three scripts (each its own production) and waits for your approval of each. |
| "Narrate today's Liberia First Read." | Finds today's edition, drafts `narration.md` if there isn't one, and asks you to approve it and confirm the editorial check. |
| "Make that one in AUTO." | AUTO: drafts and renders with no stop. Only when you say AUTO, and never for news. |
| "Regenerate section 3." | Re-renders only section 3, then makes a new master (`-r2`). The first master stays. |
| "Pause it." / "Cancel it." / "Resume it." | Pause stops after the current section; cancel after the current sentence; resume keeps what's done. |
| "How do we say Gbarnga?" / "Approve Gbarnga." | Pronunciation registry (section 5). |

## 3. The three modes

- **DRAFT**: the default for anything Claude writes. No audio until you approve the script.
- **NARRATE**: the default for scripts you supply. Narrated word for word.
- **AUTO**: drafts and narrates in one go, only when you explicitly ask for AUTO.

**News rule.** Political, civic and factual news (every Liberia First Read included) needs an
editorial-verification record before any audio: who verified it and the sources. Claude asks you
for these and never invents them. News can't run in AUTO.

## 4. What you get

Every production has its own folder:

```
C:\POZA-DIGITAL\09-OUTPUT\audio\<brand>\<project>\<YYYY-MM-DD>\<title>\
  source\            your original script, read-only, with its checksum
  script\            the text that was narrated and its approval record
  sections\          each section's takes (take01, take02 …)
  master\            the finished files
  publish-r1.txt     suggested publication description with the AI disclosure
  production.json    everything about the production
```

| Format | Detail | Default |
|---|---|---|
| WAV | 48 kHz, 24-bit, for editing and archive | yes |
| MP3 | 192 kbps, for everyday use | yes |
| M4A/AAC | 192 kbps | ask for it |
| SRT | subtitles from your script text, timing checked against the audio | ask for it |
| TXT / MD | the final approved script | ask for it |
| JSON | voice, engine, licence, disclosure, loudness achieved | ask for it |

Nothing is ever overwritten. A second production with the same title on the same day gets `-v2`;
a regenerated master gets `-r2`, `-r3`.

**Loudness.** Standard narration −16 LUFS, short-form (the `ad-30s` and `short-60s` presets)
−14 LUFS, never above −1 dBTP. Every file is measured after export, and the result says the
level achieved and whether it is in range.

**Subtitles.** The words come from your script, so names are spelled right. The timing comes
from the audio itself, and then VoiceStudio's speech recogniser listens to the master to confirm
every cue. If that check can't run or disagrees, the SRT is marked **unverified** with the
reason; it is never passed off as checked.

- **Unverified means "look at it", not "it's wrong".** Open the JSON, read the listed cues and
  play those few seconds. When the recogniser skips a cue, POZA AUDIO listens to that cue on its
  own before flagging it, so few false flags remain.
- **What the check can miss.** Shifts of the whole file, drift, and cue edges next to a pause
  are caught. A single split in the middle of a sentence that is up to about 0.6 s off can pass
  unnoticed (in tests, 0.3 s was mostly missed and 1 s mostly caught). For a high-stakes video,
  scrub those mid-sentence cue changes once.
- **Re-checking.** `recheck FOLDER` re-times and re-checks the latest master and writes a new
  `master/<name>.subtitle-check-<time>.srt` and `.json` beside it; the original SRT is not
  touched. Always use the newest subtitle-check SRT in that folder.

**AI disclosure.** "Narration generated using AI voice technology by POZA DIGITAL." goes into
the file tags, the JSON and `publish-rN.txt`. Nothing is spoken in the narration unless you ask.

## 5. Pronunciations

The registry is `poza/production/pronunciations.json`. Each entry has the spelling, the
phonetic spelling the voice reads, an optional recording of you saying it, a category and a
status: **draft → in-review → approved** (or rejected).

- Only **approved** entries are used. Your script always keeps the real spelling; only the voice
  engine sees the respelling.
- Approved so far: Weah and Wiah (wee-yah), Gbarpolu (bye-poo-lu), Gbarnga (Bahnga).
- About 110 names are seeded as drafts (counties, towns, people, ethnic groups, institutions,
  players, clubs, biblical names). Liberian ones have **no** pronunciation yet; that's yours to give.
- To review one: ask "preview Voinjama in the Poza Digital voice". You get two clips, as written
  and as respelled, in `09-OUTPUT\audio\_poza\pronunciation-previews\`.
- Changing an approved entry sends it back to in-review. Every change is kept in the history.

## 6. Licences

`poza/production/licenses.json` lists which engines may be used. All five brands count as
commercial. Cleared: Supertonic-3 (OpenRAIL-M) and KittenTTS (Apache-2.0). OmniVoice is blocked
(non-commercial). Anything not listed is blocked. There is no override switch: changing the file
is the only way, and changes are logged in it. Cloned voices would need a consent record.

## 7. Command line (Git Bash)

```bash
. ../VoiceStudio-dev-data/env.sh          # puts ffmpeg on PATH
PA=".venv/Scripts/python poza/production/cli.py"

$PA brands
$PA generate soccer-attitude matchday --file script.txt --type sports --preset short-60s
$PA generate ascend devotions --file psalm.md --type devotional --export wav,mp3,srt,json
$PA estimate liberia-unchained long-script.md
$PA status  "C:/POZA-DIGITAL/09-OUTPUT/audio/ascend/devotions/2026-12-21/be-still"
$PA approve FOLDER                      # a DRAFT
$PA verify  FOLDER --source "https://…" --source "LISGIS report"   # news
$PA render  FOLDER                      # start, resume or retry
$PA recheck FOLDER                     # re-check subtitle timing
$PA regen   FOLDER --section 3
$PA take    FOLDER --section 3 --take 1 --remaster
$PA pause   FOLDER        /  $PA cancel FOLDER
$PA batch   crixworks ads scripts-folder/ --type commercial --preset ad-30s
$PA queue list            /  $PA queue retry JOB
$PA pron list --category county
$PA pron set Voinjama --phonetic "voyn-jah-mah" --recording "C:/…/voinjama.wav"
$PA pron preview Voinjama --brand poza-digital
$PA pron approve Voinjama
$PA first-read list       /  $PA first-read narrate [--edition ID] [--test]
```

## 8. Liberia First Read

POZA Publishing House is not changed. POZA AUDIO reads its output in
`09-OUTPUT\publishing\first-read\<edition>\` and uses **`narration.md`** in that edition folder
as the narration source. If it's missing, POZA AUDIO drafts one from the edition (status: draft).
Edit it, then either approve it in the conversation or set `status: approved` at the top.
Only editions whose latest render is approved (and not a demonstration) are narrated for real;
`--test` allows a demonstration edition as a test run, titled TEST.

Voice: POZA Digital professional news presenter. Exports: WAV, MP3, SRT and JSON.

## 9. If something goes wrong

| Message | Do this |
|---|---|
| VoiceStudio is not running | Start `poza/production/start-backend.sh` and wait for "ok". |
| … is a DRAFT waiting for approval | Read the script; approve it or ask for changes. |
| … needs editorial verification | Give who verified it and the sources. |
| … not cleared for commercial use | That engine is blocked in the licence registry. |
| Only N GB free on the output drive | Free space on C: (minimum 3 GB). |
| Subtitles unverified | Read the reason and play the listed cues; see section 4. |
| Only N GB of memory is free | The engine peaks near 4 GB on long jobs. Close spare browser tabs, or restart the engine (Ctrl+C, start again) and run it again; it resumes. |
| ffmpeg was not found | Run `. ../VoiceStudio-dev-data/env.sh` first. |

Tests: `.venv/Scripts/python -m pytest poza/production/tests -q`
