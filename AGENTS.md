# AI contributor guidelines

Follow [CONTRIBUTING.md](CONTRIBUTING.md) for development, testing, and pull
requests. These instructions apply to the canonical integration repository.

## Scope and compatibility

- Start work from `dev` and use focused branches and pull requests.
- Make changes in `custom_components/vaillant_vsmart_ng` and the existing
  helpers. Generate the manual `vaillant_vsmart` variant from the canonical
  source, rather than maintaining a second implementation.
- Preserve entity identities, valid configuration entries and existing behavior
  unless an explicitly requested change requires otherwise. Match homes, rooms
  and modules by their IDs, and preserve legacy fallbacks for unavailable or
  ambiguous cloud data.
- Maintain the declared Home Assistant minimum in `hacs.json` and the separate
  current and compatibility test environments.
- Keep the published library requirement in the manifest and both requirements
  files aligned. Publish the library before pinning a new version for release.
- Never expose credentials, tokens, account identifiers or unsanitized
  diagnostics in commits, issues, pull requests or tests.

## Tests and reporting

- Use the maintained regression suite, packaging checks and lint commands in
  CONTRIBUTING.md and the workflows. Add focused regression tests for behavior
  changes.
- Run full checks for code, dependency, workflow or packaging changes. A narrow
  allowlist in `.github/scripts/code_checks.py` permits skipping expensive code
  checks on verified documentation-only changes. HACS, Hassfest and dependency
  auditing retain their own workflows.
- State exactly which checks ran and what remains unverified. Separate mocked
  regression results from real-device observations. Do not use or change a
  running Home Assistant installation without the maintainer's authorization.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/)
for new commits and prefer the same style for PR titles.

```text
<type>(<optional scope>): <description>
```

Use a concise, imperative description in English. Common types are `feat`
for new functionality, `fix` for bug fixes, `docs` for documentation, `refactor`,
`perf`, `test`, `build`, `ci`, and `chore` (including dependency maintenance).
Use a body when the reason is not obvious. Use `!` or a `BREAKING CHANGE:` footer
for incompatible behavior and explain the migration.

Examples:

- `fix(climate): preserve schedule setpoint fallback`
- `test(devices): cover gateway registration order`
- `docs: clarify manual installation`
- `ci: skip code checks for documentation-only changes`

## Release process

Conventional commits help humans understand the history. Versions, changelog
entries, tags, and releases are reviewed and managed explicitly. Do not enable
automatic versioning or publication, merge without maintainer authorization,
or change package versions just to land an internal CI or documentation change.

For releases, publish the library first, pin its published version in the
integration, run the complete checks for both variants, and publish the
integration and generated manual distribution after review.
