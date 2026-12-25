import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import pytest

from syrupy.assertion import SnapshotAssertion
from syrupy.extensions.amber import AmberSnapshotExtension
from syrupy.location import PyTestLocation
from syrupy.patches.pycharm_diff import patch_pycharm_diff


class EqualsAssertionError(Exception):
    def __init__(
        self,
        expected,
        actual,
        msg=None,
        preformated=False,
        real_exception=None,
    ):
        self.real_exception = real_exception
        self.expected = expected
        self.actual = actual
        self.msg = str(msg)


def _mock_item(node_id: str) -> pytest.Item:
    mock_node = MagicMock(spec=pytest.Item)
    mock_node.nodeid = node_id
    filepath, nodename = node_id.split("::")
    mock_node.name = nodename
    mock_node.path = Path(filepath)
    mock_node.obj = MagicMock()
    mock_node.obj.__module__ = Path(filepath).stem
    mock_node.obj.__name__ = nodename
    return mock_node


def _snapshot_assertion(recall: str = "stored") -> SnapshotAssertion:
    session = MagicMock()
    session.recall_snapshot.return_value = recall
    session.register_request = MagicMock()
    return SnapshotAssertion(
        session=session,
        extension_class=AmberSnapshotExtension,
        test_location=PyTestLocation(
            _mock_item("/tests/module/test_file.py::test_example")
        ),
        update_snapshots=False,
    )


@pytest.fixture
def teamcity_diff_tools(monkeypatch: pytest.MonkeyPatch):
    teamcity = ModuleType("teamcity")
    diff_tools = ModuleType("teamcity.diff_tools")
    diff_tools.EqualsAssertionError = EqualsAssertionError
    monkeypatch.setitem(sys.modules, "teamcity", teamcity)
    monkeypatch.setitem(sys.modules, "teamcity.diff_tools", diff_tools)
    return diff_tools


def test_pycharm_patch_rewrites_snapshot_on_the_right(teamcity_diff_tools):
    snapshot = _snapshot_assertion("stored")
    assert snapshot != "received"

    with patch_pycharm_diff():
        err = teamcity_diff_tools.EqualsAssertionError(
            expected="received",
            actual=snapshot,
        )

    assert err.expected == "stored"
    assert err.actual == repr("received")


def test_pycharm_patch_leaves_non_snapshot_assertions_unchanged(teamcity_diff_tools):
    with patch_pycharm_diff():
        err = teamcity_diff_tools.EqualsAssertionError(
            expected=[1, 3],
            actual=[1, 2, 3],
        )

    assert err.expected == [1, 3]
    assert err.actual == [1, 2, 3]


def test_pycharm_patch_leaves_real_exceptions_unchanged(teamcity_diff_tools):
    snapshot = _snapshot_assertion("stored")
    assert snapshot != "received"
    real_exception = ZeroDivisionError("division by zero")

    with patch_pycharm_diff():
        err = teamcity_diff_tools.EqualsAssertionError(
            expected=snapshot,
            actual="received",
            real_exception=real_exception,
        )

    assert err.expected is snapshot
    assert err.actual == "received"
    assert err.real_exception is real_exception


def test_pycharm_patch_leaves_snapshot_assertion_exceptions_unchanged(
    teamcity_diff_tools,
):
    snapshot = _snapshot_assertion("stored")
    snapshot.session.recall_snapshot.side_effect = RuntimeError("boom")
    assert snapshot != "received"
    assert snapshot.executions[0].exception is not None

    with patch_pycharm_diff():
        err = teamcity_diff_tools.EqualsAssertionError(
            expected=snapshot,
            actual="received",
        )

    assert err.expected is snapshot
    assert err.actual == "received"
