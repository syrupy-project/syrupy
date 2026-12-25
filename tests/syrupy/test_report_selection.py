from pathlib import Path
from types import SimpleNamespace

from syrupy.report import SnapshotReport


def _report() -> SnapshotReport:
    return SnapshotReport(
        base_dir=Path("/tmp"),
        collected_items=set(),
        selected_items={},
        options=SimpleNamespace(keyword="", file_or_dir=[], pyargs=False),
        assertions=[],
    )


def test_provided_nodes_match_all_snapshots_when_unfiltered() -> None:
    report = _report()
    assert report._provided_nodes_match_name(
        snapshot_location="/tmp/test_a.ambr",
        snapshot_name="test_a",
        provided_nodes=[],
    )


def test_provided_nodes_match_only_selected_snapshot_names() -> None:
    report = _report()
    provided = [["TestClass", "test_a"]]

    assert report._provided_nodes_match_name(
        snapshot_location="/tmp/test_a.ambr",
        snapshot_name="TestClass.test_a",
        provided_nodes=provided,
    )
    assert not report._provided_nodes_match_name(
        snapshot_location="/tmp/test_a.ambr",
        snapshot_name="TestClass.test_b",
        provided_nodes=provided,
    )
