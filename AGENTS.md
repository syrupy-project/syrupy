# AGENTS.md

Instructions for coding agents working on Syrupy.

## What Syrupy is

Syrupy is a pytest snapshot plugin. Tests assert that computed results stay the same by comparing them to committed snapshot files. The default extension writes Amber (`.ambr`) files. Other extensions write JSON, raw single files, images, and optional visual PNG diffs.

Read [README.md](README.md) and [CONTRIBUTING.md](CONTRIBUTING.md) before changing code. Know how snapshot serialization, matchers, unused-snapshot cleanup, and `--snapshot-update` work.

## Official stance

- AI-generated contributions are allowed.
- Disclosure is optional. A human reviews every accepted change regardless of how it was produced.
- The submitter must have read and understood the change and be able to discuss and defend it.
- If a maintainer asks a question on a pull request or issue, a human should answer. Discussion is between humans.
- Fully hands-free or autonomous contributions, where the submitter has not read the project or does not know what Syrupy is, are not accepted.
- A human reviews every change accepted into the project.

See [CONTRIBUTING.md](CONTRIBUTING.md#ai-contributions) for the full stance, including why disclosure is optional.

## Setup

Development requires Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

```sh
. script/bootstrap
inv --list
inv test
inv lint
inv test --coverage
```

`inv` is the short form of `invoke`. Tasks run inside the local `.venv`.

## Layout

- `src/syrupy/`: plugin source. The pytest entry point is `syrupy` in `pyproject.toml`.
- `src/syrupy/extensions/`: Amber, JSON, single-file, image, and visual extensions.
- `src/syrupy/matchers.py`: snapshot matchers, including `round_floats` and `path_value`.
- `src/syrupy/session.py`, `location.py`, `report.py`: collection, snapshot paths, unused detection, and reporting.
- `tests/`: unit and integration tests. Snapshot files live under `__snapshots__` next to the tests that own them.
- `benchmarks/`: performance suite. Run with `inv benchmark`.

## Quality bar

- Aim for 100% test coverage. New or changed behavior needs tests. Do not drop coverage.
- Keep the code fully typed. `inv lint` runs `mypy --strict` on `src` and `benchmarks`, plus Ruff.
- Prefer `pathlib` over `os.path`.
- Write US English in docs, comments, and docstrings.
- Do not drive-by refactor unrelated code.
- Do not weaken or delete tests to make a change pass.

## Breaking changes

Any change that would require a Syrupy consumer to update committed snapshots is a breaking change, even when the change is a bug fix.

Prefer landing new behavior as opt-in so existing snapshots stay the same. Follow existing patterns: Amber serializer plugins, `round_floats`, the `syrupy[visual]` extra, and flags such as `--snapshot-update-new-only`.

If you believe a change is breaking, explain why in the pull request description. Ideally also note it in the commit message, for example with a Conventional Commits `!` or a `BREAKING CHANGE:` footer.

## Contribution workflow

1. Read the project and the related code.
2. Search related open and closed issues.
3. File a GitHub issue with the matching template before opening a pull request.
4. Implement the change and add tests.
5. Run `inv test` and `inv lint` locally. Use `inv test --coverage` when checking coverage.
6. Open a pull request with the repository template. Link the issue.
7. Tick the template checkboxes. Do not write in the pull request description that tests or lint were run. CI will run the suite.

Do not open an issue or pull request unless the human operator has reviewed the change and will own the discussion.

Do not reply to maintainer questions unless the human operator has reviewed and approved the reply.

## Pull requests

Follow [.github/PULL_REQUEST_TEMPLATE.md](.github/PULL_REQUEST_TEMPLATE.md).

- Use a Conventional Commits title.
- Link the related issue.
- Fill in the Breaking changes section.
- Confirm that you have read and understood the change and will answer maintainer questions yourself.

## Pointers

- Human contributing guide: [CONTRIBUTING.md](CONTRIBUTING.md)
- Compatibility table: [README.md](README.md#pytest-and-python-compatibility)
- Bug report template: [.github/ISSUE_TEMPLATE/bug_report.md](.github/ISSUE_TEMPLATE/bug_report.md)
- Feature request template: [.github/ISSUE_TEMPLATE/feature_request.md](.github/ISSUE_TEMPLATE/feature_request.md)
