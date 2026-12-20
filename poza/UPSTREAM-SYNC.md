# Pulling upstream updates safely

Remotes on the PC: `origin` = `thepoza/voicestudio` (your fork),
`upstream` = `debpalash/VoiceStudio`.

Branch roles:
- `main` mirrors upstream `main`. Never commit to it.
- `dev` is your working branch: upstream + your changes.
- Tags `poza-baseline-*` mark validated states you can return to.

## Routine update

```bash
cd /c/POZA-DIGITAL/VoiceStudio-dev
git status                      # must be clean; commit or stash first
git fetch upstream --tags
git log --oneline dev..upstream/main | head -50   # read what's coming
git checkout main && git merge --ff-only upstream/main && git push origin main
git checkout dev && git merge main                 # resolve conflicts if any
```

If `--ff-only` fails, `main` has drifted from upstream: stop and look before
forcing anything.

## After every update

1. Re-run setup with CPU torch (export it so both commands see it):

   ```bash
   export OMNIVOICE_TORCH_VARIANT=cpu
   bun install --frozen-lockfile && bun run setup:api
   ```
2. Database migrations run on start (alembic); back up
   `VoiceStudio-dev-data\data` first if the update mentions schema changes.
3. Run the suites and compare to the baseline in SETUP.md. New failures outside
   the known groups in TROUBLESHOOTING.md are real.
4. Launch, generate a short sample, and check MCP `check_health`.
5. If all good: `git push origin dev` and tag `poza-baseline-vX.Y`.

## Rolling back

```bash
git checkout dev && git reset --hard poza-baseline-v1.0   # local only
```

Data in `VoiceStudio-dev-data` is not versioned by git; keep a copy before big
updates. Read upstream `CHANGELOG.md` `[Unreleased]` and the release notes for
anything marked as a migration.
