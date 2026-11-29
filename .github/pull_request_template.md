## Summary

<!-- What changed and why, in 2–4 sentences. -->

## Related issue

<!-- Link the issue/ticket, or write "None". -->

## Type of change

- [ ] Feature
- [ ] Fix
- [ ] Refactor / cleanup
- [ ] Docs / ops
- [ ] Dependency update

## What changed

<!-- Bullet the important pieces. Mention user-visible behavior. -->

## How tested

<!-- Paste the actual commands and results, not just "tests pass". -->

- Backend:
  - [ ] Focused tests: `cd services/api && python -m pytest <files> -q`
  - [ ] Full suite only if the change is cross-cutting (model, migration, config, auth, DB engine)
- Frontend:
  - [ ] `npx tsc --noEmit`
  - [ ] `npm run build`
- Manual:
  - [ ] <!-- flow, account, environment -->

## Deployment notes

- Migrations: <!-- revision id, or "none" -->
- New/changed env vars: <!-- names only, never values; or "none" -->
- Feature flags / plan gates: <!-- or "none" -->
- Rollback: <!-- how to revert safely -->

## Screenshots / recordings

<!-- For UI changes. Remove this section if not applicable. -->

## Checklist

- [ ] Only the intended files are in the diff.
- [ ] No secrets, tokens, customer data, or `.env` values are committed.
- [ ] Model changes include an Alembic migration in the same PR.
- [ ] Docs / readiness report updated when behavior or operational state changed.
- [ ] No production data was modified during testing.
