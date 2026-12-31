import argparse
import contextlib
import sys
from collections.abc import Iterator
from functools import lru_cache
from gettext import gettext
from typing import Any

import pytest

from syrupy.extensions.base import SnapshotCollectionStorage

from .assertion import DiffMode, SnapshotAssertion
from .exceptions import FailedToLoadModuleMember
from .extensions import DEFAULT_EXTENSION
from .location import PyTestLocation
from .patches.pycharm_diff import patch_pycharm_diff
from .session import SnapshotSession
from .terminal import (
    disable_color,
    received_style,
    reset,
    snapshot_style,
)
from .utils import (
    import_module_member,
    is_xdist_worker,
)

# Global to have access to the session in `pytest_runtest_logfinish` hook
_syrupy: SnapshotSession | None = None


@lru_cache(maxsize=1)
def __import_extension(value: str | None) -> Any:
    if not value:
        return DEFAULT_EXTENSION
    try:
        return import_module_member(value)
    except FailedToLoadModuleMember as e:
        raise argparse.ArgumentTypeError(e) from e


def pytest_addoption(parser: "pytest.Parser") -> None:
    """
    Exposes snapshot plugin configuration to pytest.
    https://docs.pytest.org/en/latest/reference.html#_pytest.hookspec.pytest_addoption
    """
    group = parser.getgroup("syrupy")
    group.addoption(
        "--snapshot-update",
        action="store_true",
        default=False,
        dest="update_snapshots",
        help="Update snapshots",
    )
    group.addoption(
        "--snapshot-update-new-only",
        action="store_true",
        default=False,
        dest="update_new_snapshots_only",
        help="Write snapshots that do not exist yet, but do not modify existing ones",
    )
    group.addoption(
        "--snapshot-warn-unused",
        action="store_true",
        default=False,
        dest="warn_unused_snapshots",
        help="Do not fail on unused snapshots",
    )
    group.addoption(
        "--snapshot-disable-unused",
        action="store_true",
        default=False,
        dest="disable_unused_snapshots",
        help=(
            "Disable unused snapshot detection entirely (not recommended). "
            "Skips discovery/reporting of unused snapshots and does not "
            "remove them on --snapshot-update"
        ),
    )
    group.addoption(
        "--snapshot-no-cleanup",
        action="store_true",
        default=False,
        dest="no_cleanup",
        help="Do not delete unused snapshots when updating with --snapshot-update",
    )
    group.addoption(
        "--snapshot-details",
        action="store_true",
        default=False,
        dest="include_snapshot_details",
        help="Include details of unused snapshots in the final report",
    )

    # We lazy evaluate the default extension since pytest-xdist requires
    # all pytest options to be serializable.
    group.addoption(
        "--snapshot-default-extension",
        default=None,
        dest="default_extension",
        help="Specify the default snapshot extension",
    )

    group.addoption(
        "--snapshot-no-colors",
        action="store_true",
        default=not sys.stdout.isatty(),
        dest="no_colors",
        help="Disable test results output highlighting",
    )
    group.addoption(
        "--snapshot-patch-pycharm-diff",
        action="store_true",
        default=False,
        dest="patch_pycharm_diff",
        help="Patch PyCharm diff",
    )
    group.addoption(
        "--snapshot-diff-mode",
        default=DiffMode.DETAILED,
        choices=list(DiffMode),
        type=DiffMode,
        dest="diff_mode",
        help="Controls how diffs are represented on snapshot assertion failure",
    )
    group.addoption(
        "--snapshot-ignore-file-extensions",
        dest="ignore_file_extensions",
        help="Comma separated list of file extensions to ignore when discovering snapshots",
        type=lambda v: v.split(","),
    )
    group.addoption(
        "--snapshot-dirname",
        dest="snapshot_dirname",
        default="__snapshots__",
        help="Directory name to use to store snapshots",
    )
    group.addoption(
        "--snapshot-declaration-order",
        action="store_true",
        default=False,
        dest="snapshot_declaration_order",
        help=(
            "(Experimental) Write amber snapshots in pytest "
            "collection/declaration order instead of alphabetical name order"
        ),
    )
    group.addoption(
        "--snapshot-file-lock-timeout",
        type=float,
        default=60.0,
        dest="snapshot_file_lock_timeout",
        help=(
            "Seconds to wait for an exclusive amber snapshot file lock under "
            "pytest-xdist (default: 60). Locking is enabled automatically when "
            "xdist is distributing work."
        ),
    )


def __terminal_color(
    config: "pytest.Config",
) -> "contextlib.AbstractContextManager[None]":
    if config.option.no_colors:
        return disable_color()
    else:
        # No-op to avoid unnecessary work
        return contextlib.nullcontext()


@pytest.hookimpl(tryfirst=True)
def pytest_assertrepr_compare(
    config: "pytest.Config", op: str, left: Any, right: Any
) -> list[str] | None:
    """
    Return explanation for comparisons in failing assert expressions.
    https://docs.pytest.org/en/latest/reference.html#pytest.hookspec.pytest_assertrepr_compare
    """
    if not isinstance(left, SnapshotAssertion) and not isinstance(
        right, SnapshotAssertion
    ):
        # Shortcut to minimise overhead in the case of other unrelated assertions
        return None

    with __terminal_color(config):
        received_name = received_style("[+ received]")

        def snapshot_name(name: str) -> str:
            return snapshot_style(f"[- {name}]")

        if isinstance(left, SnapshotAssertion):
            assert_msg = reset(f"{snapshot_name(left.name)} {op} {received_name}")
            return [assert_msg] + left.get_assert_diff(
                diff_mode=config.option.diff_mode
            )
        assert isinstance(right, SnapshotAssertion)
        assert_msg = reset(f"{received_name} {op} {snapshot_name(right.name)}")
        return [assert_msg] + right.get_assert_diff(diff_mode=config.option.diff_mode)


def pytest_sessionstart(session: Any) -> None:
    """
    Initialize snapshot session before tests are collected and ran.
    https://docs.pytest.org/en/latest/reference.html#_pytest.hookspec.pytest_sessionstart
    """

    # Override the snapshot dirname in the base SnapshotCollectionStorage class with the pytest config.
    SnapshotCollectionStorage.snapshot_dirname = session.config.option.snapshot_dirname

    session.config._syrupy = SnapshotSession(
        pytest_session=session,
        ignore_file_extensions=session.config.option.ignore_file_extensions,
    )
    global _syrupy
    _syrupy = session.config._syrupy
    session.config._syrupy.start()


@pytest.hookimpl(tryfirst=True)
def pytest_collectstart(collector: Any) -> None:
    """
    Record every test module pytest collects, including those that yield no test:
    a module kept out of collection (`--ignore`, `pytest_ignore_collect`) never gets
    here, which is what tells its snapshots apart from those of a module whose tests
    were removed.
    https://docs.pytest.org/en/latest/reference.html#_pytest.hookspec.pytest_collectstart
    """
    if isinstance(collector, pytest.Module):
        config: Any = collector.config
        config._syrupy.collect_module(collector.path)


def pytest_collection_modifyitems(
    session: Any, config: Any, items: list["pytest.Item"]
) -> None:
    """
    Mark snapshot tests and record the current item list.

    Collection recording also happens in ``pytest_itemcollected``, which sees
    every item before another plugin or conftest can remove it. This hook still
    records items so tests added during collection modification are not missed.
    https://docs.pytest.org/en/latest/reference.html#_pytest.hookspec.pytest_collection_modifyitems
    """
    for item in items:
        if "snapshot" in getattr(item, "fixturenames", ()):
            item.add_marker("syrupy_snapshot")
    config._syrupy.collect_items(items)


def pytest_itemcollected(item: "pytest.Item") -> None:
    """
    Record every collected test, whatever removes it from the run afterwards.
    https://docs.pytest.org/en/latest/reference.html#_pytest.hookspec.pytest_itemcollected
    """
    config: Any = item.config
    config._syrupy.collect_items([item])


def _last_failed_filtered_collection(config: Any) -> bool:
    """True when ``--lf`` dropped tests before syrupy could record them.

    pytest removes files with no failures, and passing tests inside files that
    did fail, during collection. An empty last-failed cache does not filter
    (``--lfnf=all`` reruns the suite). The flags read here are pytest-private
    and have been stable since pytest 8; if they disappear, this returns False
    and unused-snapshot cleanup follows collected == selected again.
    """
    if not getattr(config.option, "lf", False):
        return False
    manager = config.pluginmanager
    lfplugin = manager.get_plugin("lfplugin")
    # _skipped_files is an int counter. Truthiness covers a missing attribute too.
    if lfplugin is not None and getattr(lfplugin, "_skipped_files", False):
        return True
    wrapper = manager.get_plugin("lfplugin-collwrapper")
    return bool(
        wrapper is not None
        and getattr(wrapper, "_collected_at_least_one_failure", False)
    )


def pytest_collection_finish(session: Any) -> None:
    """
    After collection has been performed and modified.
    https://docs.pytest.org/en/latest/reference.html#_pytest.hookspec.pytest_collection_finish
    """
    session.config._syrupy._lf_filtered = _last_failed_filtered_collection(
        session.config
    )
    session.config._syrupy.select_items(session.items)


class DeferXDist:
    """Defer pytest-xdist hook functions."""

    def pytest_testnodedown(self, node: Any, error: Any) -> None:
        """
        Collect a pytest-xdist worker's snapshot report as the worker shuts down.
        Runs on the controller; the payload is published via ``config.workeroutput``.
        https://pytest-xdist.readthedocs.io/en/stable/distribution.html
        """
        workeroutput = getattr(node, "workeroutput", None)
        syrupy = getattr(node.config, "_syrupy", None)
        if workeroutput and syrupy:
            report = workeroutput.get("syrupy_report")
            if report is not None:
                syrupy.add_worker_report(report)
            sidecars = workeroutput.get("syrupy_write_sidecars")
            if sidecars:
                syrupy.add_written_snapshot_locations(sidecars)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "syrupy_snapshot: test directly or indirectly uses the snapshot fixture",
    )
    if config.pluginmanager.hasplugin("xdist") or config.pluginmanager.hasplugin(
        "xdist.plugin"
    ):
        config.pluginmanager.register(DeferXDist())


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    """
    After each of the setup, call and teardown runtest phases of an item.
    https://docs.pytest.org/en/8.0.x/reference/reference.html#pytest.hookspec.pytest_runtest_logreport
    """
    global _syrupy
    # The outcome will be passed in the teardown phase even if skipped
    if _syrupy and report.when != "teardown":
        _syrupy.ran_item(report.nodeid, report.outcome)


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session: "pytest.Session", exitstatus: int) -> None:
    """
    Finish session run and set exit status.
    https://docs.pytest.org/en/latest/reference.html#_pytest.hookspec.pytest_sessionfinish
    """
    session.exitstatus |= exitstatus | session.config._syrupy.finish()  # type: ignore[attr-defined]


def pytest_terminal_summary(
    terminalreporter: Any, exitstatus: int, config: Any
) -> None:
    """
    Add syrupy report to pytest.
    https://docs.pytest.org/en/latest/reference.html#_pytest.hookspec.pytest_terminal_summary
    """
    if is_xdist_worker():
        # There is no need for pytest-xdist worker processes to generate a
        # summary and doing so has been seen to cause CPU spin and delays to
        # test run shutdown.
        return

    with __terminal_color(config):
        is_printing_report = False
        for line in terminalreporter.config._syrupy.report.lines:
            has_report_line = bool(line.strip())
            if has_report_line and not is_printing_report:
                terminalreporter.write_sep("-", gettext("snapshot report summary"))
                is_printing_report = True
            if is_printing_report:
                terminalreporter.write_line(line)


@pytest.fixture
def snapshot(request: "pytest.FixtureRequest") -> "SnapshotAssertion":
    return SnapshotAssertion(
        update_snapshots=request.config.option.update_snapshots,
        update_new_snapshots_only=request.config.option.update_new_snapshots_only,
        extension_class=__import_extension(request.config.option.default_extension),
        test_location=PyTestLocation(request.node),
        session=request.session.config._syrupy,  # type: ignore
    )


@pytest.fixture(scope="session", autouse=True)
def _syrupy_apply_ide_patches(request: "pytest.FixtureRequest") -> Iterator[None]:
    if request.config.option.patch_pycharm_diff:
        with patch_pycharm_diff():
            yield
    else:
        yield
