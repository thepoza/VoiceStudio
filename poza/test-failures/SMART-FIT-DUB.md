# Bug record: Smart Fit dub export ends before its audio

**Status: open, not currently reproducible.** Found 2026-12-19. No fix attempted.

**Symptom.** With Smart Fit dubbing, the exported video can stop 0.2 to 0.8 s before
the dubbed audio ends, so the last words play over nothing or are cut.

| Test in `tests/test_smart_fit_export.py` | Video | Expected |
|---|---|---|
| `test_batched_path_with_batch_size_two` | 11.34 s | 11.5 s |
| `test_batched_tail_pad_branch_freezes_last_frame` | 11.34 s | 12.1 s |
| `test_export_tpad_branch_track_longer_than_video` | 11.47 s | 12.0 s |

**What we know**
- All three failed in the Phase 1 full run and in both Phase 1 reruns, with the same lengths.
- The same evening all 43 tests in the file passed in three full runs, and the affected
  ones passed again with ffmpeg 8.1.1 and 7.1 each forced, and beside other test files.
- The code is in `backend/services/video_retime.py` (`render_retimed_video`,
  `build_chunk_filter_graph`). A comment there says some ffmpeg 7.x builds silently
  ignore the freeze-last-frame step, which would match two of the three. Running that
  step by hand gave the right length on both ffmpeg versions here.

**Cause: unknown.** Something differed between the Phase 1 session and later ones.

**Next step.** On the next failure, save the exact ffmpeg path, the command and the
partial slices before anything is cleaned up. Until then, check the final second of
every Smart Fit export.
