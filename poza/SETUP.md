# Development setup (POZA-DIGITAL PC)

Validated 2026-12-19 on upstream `0.6.2-beta.1` (fork branch `dev`).

## Hardware

| Part | Value |
|---|---|
| CPU | Intel Core i7-7700HQ |
| RAM | 15.9 GB |
| GPU | NVIDIA GTX 1050, 4 GB VRAM, driver 528.79 |
| OS | Windows 10 Home 19045 |
| Disk | Drive C about 96% full (~20 GB free). Watch this before model downloads. |

The GTX 1050 is below the 6 GB VRAM the default OmniVoice engine suggests, and
the developer setup's default CUDA PyTorch build does not support this card.
This setup therefore runs **CPU PyTorch** (`OMNIVOICE_TORCH_VARIANT=cpu`).

## Tools

Git 2.39.0 · Node 26.13.1 · Bun 1.4.2 (user install) · uv 0.11.19 ·
Python 3.11.9 · ffmpeg 8.1.1

## Folders

| What | Path |
|---|---|
| Source checkout | `C:\POZA-DIGITAL\VoiceStudio-dev` |
| Dev data root | `C:\POZA-DIGITAL\VoiceStudio-dev-data` |
| App audio output | `C:\POZA-DIGITAL\VoiceStudio-dev-data\data\outputs` |
| Models / HF cache | `C:\POZA-DIGITAL\VoiceStudio-dev-data\models` |
| Electron profile | `C:\POZA-DIGITAL\VoiceStudio-dev-data\electron-profile` |
| Test logs | `C:\POZA-DIGITAL\VoiceStudio-dev-data\logs` |

Everything stays under `C:\POZA-DIGITAL`, separate from any installed
VoiceStudio. The desktop app is **not installed** on this PC; the 0.6.1
installer in Downloads is left untouched.

## Launch (Git Bash)

```bash
. /c/POZA-DIGITAL/VoiceStudio-dev-data/env.sh   # sets OMNIVOICE_DATA_DIR, OMNIVOICE_CACHE_DIR, temp dirs
export OMNIVOICE_TORCH_VARIANT=cpu OMNIVOICE_PORT=3910
cd /c/POZA-DIGITAL/VoiceStudio-dev/electron
node scripts/dev.mjs -- '--user-data-dir=C:\POZA-DIGITAL\VoiceStudio-dev-data\electron-profile'
```

Keep `OMNIVOICE_TORCH_VARIANT=cpu`: plain `bun run dev` would install the CUDA
build, which does not work on this card. The backend then listens on
`http://127.0.0.1:3910` (health: `GET /health`).

## Sample narration

| How | File | Length | Time |
|---|---|---|---|
| REST API | `...\VoiceStudio-dev-data\sample.wav` | 5.21 s, 24 kHz mono WAV | 37.6 s incl. first model download |
| MCP server | `...\VoiceStudio-dev-data\sample-mcp.wav` | 5.99 s | 7.3 s |
| Claude Code via MCP | `...\VoiceStudio-dev-data\sample-claude.wav` | 7.74 s | – |

Engine: KittenTTS `kitten-tts-mini-0.8` (78 MB) on CPU. English only, no cloning.

## MCP and agent skill

The MCP server is mounted on the running backend at `http://127.0.0.1:3910/mcp/`
(19 tools, see upstream `docs/mcp.md`). It only works while the app runs.

```bash
claude mcp add --scope user --transport http voicestudio http://127.0.0.1:3910/mcp/
```

The agent skill is upstream's `skills/voicestudio`, copied to
`%USERPROFILE%\.claude\skills\voicestudio`. The skill's examples use port
3900; on this PC the dev backend is on 3910.

For Claude to get audio as files instead of inline base64, add before the
launch command:

```bash
export OMNIVOICE_MCP_OUTPUT_MODE=files
export OMNIVOICE_MCP_BASE_PATH='C:\POZA-DIGITAL\VoiceStudio-dev-data\mcp-output'
```

Verified from Claude Code: `check_health` then `generate_speech` produced
`...\VoiceStudio-dev-data\sample-claude.wav` (7.74 s, 24 kHz mono, KittenTTS on CPU).
The app must be running, or Claude Code shows the server as not connected.

Undo (PowerShell):

```powershell
claude mcp remove voicestudio -s user
Remove-Item -Recurse "$env:USERPROFILE\.claude\skills\voicestudio"
```

Claude config backups from setup are in `VoiceStudio-dev-data\backup`; keep
that folder private (it can hold sign-in details).

## Test baseline

| Suite | Command | Passed | Failed | Skipped |
|---|---|---|---|---|
| Type check | `bun run typecheck` | pass | – | – |
| Electron | `bun run test` | 6,659 | 1 | 36 |
| Python (repo) | `uv run --no-sync pytest tests -q` | 19,074 | 273 + 14 errors | 280 (+8 xfail, 1 xpass) |
| Python (backend) | `uv run --no-sync pytest backend/tests -q` | 771 | 0 | 14 |

Always use `--no-sync`: a plain `uv run` can reinstall the CUDA build.
Almost all failures come from this Windows setup, not the app. See
[TROUBLESHOOTING.md](TROUBLESHOOTING.md). Treat these numbers as the baseline:
after an upstream update, new failures outside these groups are real.
