#!/usr/bin/env bash
# Start the VoiceStudio dev backend for POZA AUDIO (Git Bash). Ctrl+C stops it safely.
# Same as poza/voice-library/start-backend.sh, plus the small CPU speech recogniser
# (faster-whisper base.en, already downloaded in Phase 2) used to verify subtitle timing.
# Offline mode means a missing model is reported, never downloaded behind your back.
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
. "$here/../VoiceStudio-dev-data/env.sh"
export OMNIVOICE_TORCH_VARIANT=cpu OMNIVOICE_PORT=3910 OMNIVOICE_TTS_BACKEND=kittentts
# ASR_MODEL_FASTER is what the in-process faster-whisper backend reads; ASR_MODEL_FW only
# reaches the isolated variant, so both are set.
export OMNIVOICE_ASR_BACKEND=faster-whisper
export ASR_MODEL_FASTER=Systran/faster-whisper-base.en ASR_MODEL_FW=Systran/faster-whisper-base.en
export HF_HUB_OFFLINE=1
export OMNIVOICE_MCP_OUTPUT_MODE=files
export OMNIVOICE_MCP_BASE_PATH='C:\POZA-DIGITAL\VoiceStudio-dev-data\mcp-output'
cd "$here" && exec .venv/Scripts/python backend/main.py
