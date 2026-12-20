# Phase 1 test failures, classified

Every failure from the 2026-12-19 baseline run of `tests/` on this Windows PC.
Nothing was skipped, edited or marked as expected. One line per test, with its
evidence, is in [failures.csv](failures.csv); `classify.py` rebuilds it from the logs.

| Class | Count | Cause | Real app problem? |
|---|---|---|---|
| `bash-stub` | 131 | `bash` opens the empty WSL stub | No. All 131 pass with Git Bash. |
| `python3-store-stub` | 70 | `python3` opens the Microsoft Store stub | No. PC setup. |
| `windows-assumption` | 66 | Mostly tests that expect Linux paths, file names or tools | Unlikely. Sorted from the error messages, not debugged one by one. |
| `test-interference` | 11 | Fail only in the full run (WinError 193) | No. All pass when run alone. |
| `slow-app-start` | 4 | App start-up ran past the test's time limit | Unconfirmed. They also ran out of time when rerun on 2026-12-19. |
| `smart-fit` | 3 | Exported video shorter than its audio | **Open.** See [SMART-FIT-DUB.md](SMART-FIT-DUB.md). |
| `check-upstream` | 2 | The Microsoft Store build's code-blocking rule did not trigger on Windows | **Possibly.** Only affects Store builds, which we do not make. |
| **Total** | **287** | 273 failures + 14 errors | |

The Electron suite's one baseline failure is separate: a GPU test reads this PC's real
GPU instead of a mocked one (test bug). `backend/tests` had no failures.

The earlier summary counted 69 `python3` cases; one more was hidden behind a different
error message.
