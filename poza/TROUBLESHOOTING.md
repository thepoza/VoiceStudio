# Troubleshooting (POZA-DIGITAL PC)

## Setup and launch

| Symptom | Cause | Fix |
|---|---|---|
| CUDA errors or "no kernel image" on start | Default dev setup installs CUDA PyTorch the GTX 1050 can't use | Set `OMNIVOICE_TORCH_VARIANT=cpu` before launching (see SETUP.md) |
| Port already in use | Another VoiceStudio on 3900/3910 | Stop it, or set a different `OMNIVOICE_PORT` |
| Generation out of memory or very slow | 4 GB VRAM / CPU | Use KittenTTS, OmniVoice GGUF Q4_K_M or another CPU engine (ENGINES.md) |
| Downloads fail or disk errors | Drive C nearly full | Free space; models live in `VoiceStudio-dev-data\models` |
| MCP tools fail in Claude | Dev app not running | Launch the app first; MCP lives on the backend at `:3910/mcp/` |
| Env vars not seen by the app | `setx` truncates and doesn't reach the current shell | Use `env.sh` in Git Bash, or PowerShell `[Environment]::SetEnvironmentVariable` |

## Known test failures on this PC (baseline)

| Group | Count | Cause | Fix |
|---|---|---|---|
| Electron GPU test | 1 | Test reads the real GPU instead of a mocked one | Test bug; app picked the right device |
| Shell tests | 131 | Windows `bash` is the empty WSL stub (PATH order doesn't help) | Run with the local plugin `VoiceStudio-dev-data\rerun\winfix.py`; all 131 then pass (see below) |
| Build/release script tests | 69 | `python3` opens the Microsoft Store stub | Disable the App Execution Alias for python3, or alias it to the real Python |
| POSIX assumptions | 69 | Tests expect Linux/macOS paths, filenames or tools | Expected on Windows; upstream CI covers them on Linux/macOS |
| Smart Fit export (`tests/test_smart_fit_export.py`) | 3 | Exported video ends 0.5–0.8 s before its audio | **Possible real bug.** Not yet traced. Check before relying on Smart Fit dubbing exports. |

Shell tests with the Git Bash plugin (Git Bash):

```bash
cd /c/POZA-DIGITAL/VoiceStudio-dev
PYTHONPATH='C:\POZA-DIGITAL\VoiceStudio-dev-data\rerun' uv run --no-sync pytest tests -q -p winfix
```

Logs: `C:\POZA-DIGITAL\VoiceStudio-dev-data\logs`. Backend log:
`C:\POZA-DIGITAL\VoiceStudio-dev-data\data\omnivoice.log`.
