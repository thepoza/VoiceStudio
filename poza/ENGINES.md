# Voice engines for this PC

Upstream's full list, with setup per engine, is `docs/engines/README.md`.
This page narrows it to what fits a 4 GB GTX 1050 + CPU PyTorch.

## Works now

| Engine | Use | Notes |
|---|---|---|
| Supertonic-3 | Brand narration (main voice) | CPU, 44.1 kHz, 7 preset voices, no cloning. Installed and licence accepted in Phase 2. |
| KittenTTS | Fast English narration | CPU, 78 MB, 8 preset voices, no cloning. Used for the baseline sample. |

## Good next candidates (CPU or low VRAM)

| Engine | Use | Notes |
|---|---|---|
| OmniVoice GGUF (Q4_K_M ~659 MB / Q8_0 ~945 MB) | **Non-commercial licence, so not for ads or monetised video.** Cloning + voice design, many languages | Low-VRAM build of the default engine; CUDA, Vulkan or CPU. Native binary ships in the desktop installers; from source see upstream `docs/engines/omnivoice-gguf.md`. |
| PocketTTS (Kyutai) | Light cloning on CPU | `uv sync --extra pockettts` + license |
| Sherpa-ONNX | Offline presets | `pip install sherpa-onnx` + model dir |
| whisper.cpp / faster-whisper (small models) | Transcription, dictation | CPU fine for small/base models |

## Not a fit here

| Engine | Why |
|---|---|
| OmniVoice (default, PyTorch) | Suggests 6 GB VRAM; CPU works but is slow |
| Qwen3-TTS, Ming-3.0-tts | NVIDIA CUDA with more VRAM |
| MOSS-TTS-v1.5 (8B), dots.tts (2B), IndexTTS 2.5 | Too heavy for 4 GB / 16 GB RAM; slow on CPU |
| MLX-Audio, mlx-whisper | Apple Silicon only |

Pin an engine with `OMNIVOICE_TTS_BACKEND` / `OMNIVOICE_ASR_BACKEND`, or pick it
in the app's Model Catalogue. Check free space on C first: several engines
download multiple GB.
