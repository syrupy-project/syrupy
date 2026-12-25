from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import syrupy
from syrupy.assertion import SnapshotAssertion
from syrupy.exceptions import TaintedSnapshotError
from syrupy.extensions.amber import AmberSnapshotExtension
from syrupy.location import PyTestLocation
from tests.syrupy.test_location import mock_pytest_item


def test_terminal_summary_is_skipped_on_xdist_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
    reporter = Mock()

    syrupy.pytest_terminal_summary(reporter, 0, SimpleNamespace())

    reporter.write_sep.assert_not_called()
    reporter.write_line.assert_not_called()


def test_tainted_snapshot_assertion_asks_for_regeneration() -> None:
    session = Mock()
    session.register_request = Mock()
    session.recall_snapshot.side_effect = TaintedSnapshotError(snapshot_data="'old'")
    assertion = SnapshotAssertion(
        session=session,
        extension_class=AmberSnapshotExtension,
        test_location=PyTestLocation(
            mock_pytest_item("/tests/module/test_file.py::test_example", "test_example")
        ),
        update_snapshots=False,
    )

    assert assertion != "'new'"
    assert assertion.executions[0].recalled_data == "'old'"
    assert assertion.executions[0].exception is not None
    assert isinstance(assertion.executions[0].exception, TaintedSnapshotError)
    diff = "\n".join(assertion.get_assert_diff())
    assert "needs to be regenerated" in diff
