#!/usr/bin/env bash
# Start the VoiceStudio dev backend for brand narration (Git Bash). Ctrl+C stops it.
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
. "$here/../VoiceStudio-dev-data/env.sh"
export OMNIVOICE_TORCH_VARIANT=cpu OMNIVOICE_PORT=3910 OMNIVOICE_TTS_BACKEND=kittentts
# Models are already on disk. Offline mode skips a Hub check that took 4 minutes here.
export HF_HUB_OFFLINE=1
export OMNIVOICE_MCP_OUTPUT_MODE=files
export OMNIVOICE_MCP_BASE_PATH='C:\POZA-DIGITAL\VoiceStudio-dev-data\mcp-output'
cd "$here" && exec .venv/Scripts/python backend/main.py
