# Contributing

:tada: Thanks for taking the time to contribute! :tada:

The following is a set of guidelines for contributing to [syrupy](https://github.com/syrupy-project/syrupy).

These are mostly guidelines, not rules. Use your best judgment, and feel free to propose changes to this document.

## Table Of Contents

[Code of Conduct](#code-of-conduct)

[What should I know before I get started?](#what-should-i-know-before-i-get-started)

- [Python 3](#python-3)
- [Snapshot Testing](#snapshot-testing)
- [Releases](#releases)

[How Can I Contribute?](#how-can-i-contribute)

- [Reporting Bugs](#reporting-bugs)
- [Suggesting Enhancements](#suggesting-enhancements)
- [Your First Code Contribution](#your-first-code-contribution)
- [Pull Requests](#pull-requests)
- [Debugging](#debugging)

[Styleguides](#styleguides)

- [Commit Messages](#commit-messages)
- [Code Styleguide](#code-styleguide)
- [`pathlib` over `os.path`](#usage-of-pathlib)

[Additional Notes](#additional-notes)

- [Issue and Pull Request Labels](#issue-and-pull-request-labels)

## Code of Conduct

This project and everyone participating in it is governed by our [Code of Conduct](CODE_OF_CONDUCT.md). By participating, you are expected to uphold this code.

## What should I know before I get started

### Python 3

- Development requires Python 3.11 or newer. See the compatibility table in the [README](README.md#pytest-and-python-compatibility).
- [uv](https://docs.astral.sh/uv/) creates the local `.venv` and installs dependencies. `script/bootstrap` does this, and tasks run inside that environment.
- Python typing and hints: [typing](https://docs.python.org/3/library/typing.html)

### Snapshot Testing

- Javascript snapshot testing [jest](https://jestjs.io/docs/en/snapshot-testing)

### Releases

- Semantic versioning: [semver](https://semver.org/spec/v2.0.0.html)
- Releases are cut via the [Release](https://github.com/syrupy-project/syrupy/actions/workflows/release.yaml) workflow (`workflow_dispatch`). Choose a `strategy` of `patch`, `minor`, or `major`; do not create the GitHub release or tag by hand. Release notes are auto-generated from commits/PRs since the previous tag.
- Stable releases must be dispatched from `main`. Enable `prerelease` to bump an alpha version (e.g. `X.Y.Za1`), publish to TestPyPI, and create a GitHub prerelease; prereleases must be dispatched from `next`.

## How Can I Contribute

Before diving into writing code, please take a look at the following.

### Reporting Bugs

When attempting to fix a bug, create an issue using the "Bug report" template.

Give as much information in this issue as it allows for discussions and documentation about the decisions reached for any bugs that have been encountered.

### Suggesting Enhancements

Have an idea? Create an issue using the "Feature request" template.

Detailing in there as much as possible, the idea and any potential solutions to it, before suggesting a pull request.

### Your First Code Contribution

Have an issue to submit code changes for? See below.

#### Local development

- Clone the repository
- Run `. script/bootstrap` to create a `.venv` with uv and install development dependencies. Tasks run inside that environment
- `inv` is the short form of `invoke`. Run `inv --list` to see available commands, then `inv test` to verify the environment is set up
- Checkout a new branch and add code changes
- Add tests to verify code changes and rerun `inv test`
- See submitting [pull requests](#pull-requests)

### Pull Requests

Creating a pull request uses our template using the GitHub web interface.

Fill in the relevant sections, clearly linking the issue the change is attempting to resolve.

### Debugging

`debugpy` is installed in local development. Run `inv test -v -d` to enable the debugger (`-d` for debug). It listens on port 5678 and waits for a client. The VS Code launch config in [`.vscode/launch.json`](.vscode/launch.json) attaches to that port.

#### Debugging Performance Issues

You can run `inv benchmark` to run the full benchmark suite. The suite guards different paths:

- `test_standard` — serialization breadth and full `--snapshot-update` throughput
- `test_1000x_reads` / `test_1000x_writes` — full-selection read/write throughput (1000 parametrized tests). Also guards the quadratic discovery/read regression from [#539](https://github.com/syrupy-project/syrupy/issues/539)
- `test_partial_selection_teardown` (`benchmarks/test_partial_selection.py`) — session-finish unused detection with single-file snapshots under shard-like deselection (collected ⊃ selected)
- `test_amber_partial_marker_teardown` — unused detection after `-m` deselects most parameters of one amber file
- `test_amber_partial_split_teardown` / `test_amber_partial_split_xdist_teardown` — unused detection under pytest-split-like deselection, including xdist ([#1193](https://github.com/syrupy-project/syrupy/issues/1193))
- `test_unused_many_similar_files` — unused matching across many similarly named test files ([#1207](https://github.com/syrupy-project/syrupy/issues/1207))
- `test_amber_large_file_reads` — reading a large multi-snapshot amber file ([#837](https://github.com/syrupy-project/syrupy/issues/837), [#1156](https://github.com/syrupy-project/syrupy/issues/1156))
- `test_single_file_large_writes` — writing many large single-file snapshots ([#841](https://github.com/syrupy-project/syrupy/issues/841))
- `test_xdist_unused_merge` — unused detection and report merge under pytest-xdist ([#1188](https://github.com/syrupy-project/syrupy/issues/1188), [#1294](https://github.com/syrupy-project/syrupy/issues/1294))

Alternatively, write a test file, e.g.:

```py
# test_performance.py
import pytest
import os

SIZE = int(os.environ.get("SIZE", 1000))


@pytest.mark.parametrize("x", range(SIZE))
def test_performance(x, snapshot):
    assert x == snapshot
```

and then run:

```sh
SIZE=1000 python -m cProfile -s cumtime -m pytest test_performance.py --snapshot-update -s > profile.log
```

See the cProfile docs for metric sorting options.

For pull requests from forks, CI skips the benchmark job for security reasons. After review, maintainers can add the `ci/benchmark` label to run benchmarks and post results as a PR comment, or re-run them via the [Benchmark PR](https://github.com/syrupy-project/syrupy/actions/workflows/benchmark-pr.yaml) workflow dispatch.

## Styleguides

### Commit Messages

Provide semantic commit messages following this [convention](https://www.conventionalcommits.org/en/v1.0.0/#summary).
This informs the semantic versioning we use to control our [releases](#releases).

### Code Styleguide

A linter is available to catch most of our styling concerns.
This is provided in a pre-commit hook when setting up [local development](#local-development).

You can also run `inv lint --fix` to see and solve what issues it can.

Write US English in docs, comments, and docstrings. Do not rename identifiers, flags, or environment variables to match.

### Usage of Pathlib

`pathlib` is the preferred library when dealing with path operations. Some [documentation](https://docs.python.org/3/library/pathlib.html#correspondence-to-tools-in-the-os-module) is available to help translate `os.path`-type calls to `pathlib` calls. Documentation on `pathlib`'s API is also available on the same page.

## Additional Notes

### Issue and Pull Request Labels

Please tag issues and pull requests according to the relevant [github labels](https://github.com/syrupy-project/syrupy/issues/labels).
