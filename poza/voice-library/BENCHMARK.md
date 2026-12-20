# Voice engine benchmark

2026-12-19, Intel i7-7700HQ, 16 GB RAM, GTX 1050 (4 GB). Every engine read the same
narration, [benchmark/script.txt](benchmark/script.txt), which takes about a minute.

**Pick: Supertonic-3** for all five brands, with **KittenTTS mini** as the backup voice.

## Results

| Engine | Audio | Time to make | Seconds per second of audio | Peak RAM | Word errors | Pitch movement |
|---|---|---|---|---|---|---|
| **Supertonic-3** (M1) | 66 s, 44.1 kHz | 38 s | 0.58 | 643 MB + app | 2.4% | 9.4 |
| **KittenTTS mini** | 66 s, 24 kHz | 62 s | 0.94 | 660 MB | 1.8% | 13.8 |
| KittenTTS micro | 73 s, 24 kHz | 53 s | 0.73 | 523 MB | 1.8% | 13.6 |
| KittenTTS nano (int8) | 76 s, 24 kHz | 45 s | 0.59 | 533 MB | 1.8% | 13.7 |
| Piper LibriTTS-R | 49 s, 22 kHz | 4 s | 0.08 | 341 MB | 3.6% | 14.6 |
| Piper Norman | 49 s, 22 kHz | 4 s | 0.08 | 339 MB | 11.5% | 5.2 |
| Kokoro int8 | 52 s, 24 kHz | 101 s | 1.94 | 451 MB | 1.8% | 7.3 |

**VRAM: none.** Every engine here runs on the CPU. The GTX 1050 stayed at 0 MB
during the first runs, and Supertonic-3 has no GPU mode.

## How to read this

- **Naturalness still needs your ears.** Nobody has listened to these files yet, so this
  report gives no naturalness score. They are in `VoiceStudio-dev-data\benchmark`.
- **Word errors** come from the Whisper base.en recogniser transcribing each file. Low means
  clear speech. It also counts spelling differences, so 2% is close to clean.
- **Pitch movement** (semitones, 10th to 90th percentile) is a rough sign of expression.
  Low is flat, high is lively or erratic. It is not a score.
- Each figure is one run per engine. Other programs were open, so treat small gaps as ties.
- None of these engines takes emotion instructions. Delivery comes from the voice, the
  speed, the pauses and the writing.

## Long narration

A 1,664-word Ascend script (the sample text repeated) made 11 min 20 s of audio in
9 min 29 s, in six joined sections. Expect close to real time for documentaries.

## Liberian names

Every engine misread **Weah**, and **Gbarnga** came out as "jibarnga" or similar.
`brands.json` now respells Weah as "wee-yah", which the user approved, and Gbarnga as
"Bahnga", which is still a guess. The results above came before these respellings.

## Licences

Not legal advice. The app lists these licences as not independently reviewed.

| Engine | Voice model licence | Adverts and monetised video |
|---|---|---|
| Supertonic-3 | OpenRAIL-M (accepted 2026-12-19) | Allowed, within its list of banned uses; Supertone claims no rights in your audio |
| KittenTTS | Apache-2.0 | Allowed |
| Kokoro | Apache-2.0 | Allowed |
| Piper Norman | Public-domain recordings | Looks fine |
| Piper LibriTTS-R | CC BY 4.0 data, but built on the Lessac voice, whose terms are unclear | Avoid until checked |
| OmniVoice (the app's default) | Non-commercial | **Not allowed** |

## Not tested

- **OmniVoice and its small GGUF version**: non-commercial licence.
- **PocketTTS**: needs your own Hugging Face account and access request.
- **Kokoro** was timed outside the app. VoiceStudio only supports it on Apple computers.
- **Larger models** (Qwen3-TTS, IndexTTS, MOSS 8B, dots.tts, VoxCPM2): too heavy for this PC.

## Repeat it

In Git Bash, after `. ../VoiceStudio-dev-data/env.sh`, run `benchmark/render.py` once per
engine, one at a time, then `benchmark/score.py FOLDER`. Supertonic-3 was timed through the
app's `/generate` with no effects.
