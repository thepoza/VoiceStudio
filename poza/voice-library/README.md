# POZA AUDIO voice library

Five brand voices, four lengths, and tools that let Claude narrate a script and file it.

## Brands

| Brand | Id | Voice (Supertonic-3) | Publisher's description | Speed | Backup (KittenTTS) |
|---|---|---|---|---|---|
| Soccer Attitude | `soccer-attitude` | M1 | Lively, upbeat, confident | 1.12 | expr-voice-5-m |
| Ascend | `ascend` | M5 | Warm, soothing, storytelling | 0.92 | expr-voice-3-m |
| Liberia Unchained | `liberia-unchained` | M3 | Polished, authoritative | 0.97 | expr-voice-2-m |
| Poza Digital | `poza-digital` | F3 | Broadcast announcer | 1.05 | expr-voice-4-f |
| CRIXWORKS | `crixworks` | F4 | Crisp, confident, expressive | 1.06 | expr-voice-5-f |

All are stock synthetic voices. None is cloned from a real person by us.

The user approved all five voices on 2026-12-19.

## Presets

| Id | For | Length |
|---|---|---|
| `ad-30s` | Advertisement | 25-30 s |
| `short-60s` | YouTube Short | 45-60 s |
| `explainer` | Explainer | 3-5 min |
| `longform` | Documentary or devotional | 10-20 min |

The length comes from your script. If it misses the range, the result says how many words to
aim for. The two short presets also speed up by up to 10% to trim a small overrun.
Long scripts are rendered in sections and joined.

## Use it

1. Start the engine in Git Bash and leave it open: `poza/voice-library/start-backend.sh`
2. Ask Claude, for example: "Narrate this as a Liberia Unchained Short."

Claude uses three tools from the `poza-audio` MCP server: `list_brands`, `narrate_script` and
`narration_status`. Without Claude, in Git Bash with ffmpeg on PATH:

```bash
.venv/Scripts/python poza/voice-library/narrate.py ascend longform script.txt --title "Psalm 46"
```

Audio lands in `C:\POZA-DIGITAL\09-OUTPUT\voice-library\BRAND\PRESET\` as 48 kHz WAV at
YouTube loudness (-14 LUFS). A `.json` beside it records the script, voice and settings.

The server is registered for this Windows user. To remove it, or add it again:

```bash
claude mcp remove --scope user poza-audio
claude mcp add --scope user poza-audio -- 'C:\POZA-DIGITAL\VoiceStudio-dev\.venv\Scripts\python.exe' 'C:\POZA-DIGITAL\VoiceStudio-dev\poza\voice-library\mcp_server.py'
```

## Pronunciation dictionary

Under `pronunciation` in [brands.json](brands.json). Words match whole and in any case. Only
the voice engine sees the respelling: your script and the saved `.json` keep the original.

| Word | Said as | Status |
|---|---|---|
| Weah, Wiah | wee-yah | User-approved |
| Gbarpolu | bye-poo-lu (alternative: buy-poo-lu) | User-approved |
| Gbarnga | Bahnga | User-approved |
| CRIXWORKS | Crix Works | Unverified guess |

Weah and Wiah are variants of the same name used by different ethnic groups within the same
county. They share the same pronunciation. To use an alternative, make it the `say` value.

## Change it

Edit [brands.json](brands.json) for voices, speed, pauses, sound effects, lengths, the output
folder and pronunciations. Changes apply to the next narration.

Tests: `.venv/Scripts/python -m pytest poza/voice-library/tests -q`

See [BENCHMARK.md](BENCHMARK.md) for engine results and licences.
