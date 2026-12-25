from pathlib import Path
from unittest.mock import Mock

import pytest

from syrupy.constants import TEXT_ENCODING
from syrupy.data import Snapshot, SnapshotCollection
from syrupy.exceptions import TaintedSnapshotError
from syrupy.extensions.amber.serializer import AmberDataSerializer
from syrupy.extensions.single_file import SingleFileAmberSnapshotExtension
from syrupy.utils import snapshot_write_sidecar_paths


@pytest.fixture
def snapshot_single(snapshot):
    return snapshot.use_extension(SingleFileAmberSnapshotExtension)


def test_amber_single_file(snapshot_single):
    assert snapshot_single == 1
    assert snapshot_single == {"a": "b"}
    assert (
        snapshot_single
        == """
        Multi
        line
        string
    """
    )


def test_read_snapshot_data_from_missing_file_returns_none(tmp_path):
    ins = SingleFileAmberSnapshotExtension()
    location = tmp_path / "invalid_path.ambr"
    snapshot_data = ins.read_snapshot_data_from_location(
        snapshot_location=str(location),
        snapshot_name="test_name",
        session_id="test_id",
    )
    assert snapshot_data is None


def test_read_snapshot_data_from_tainted_file_raises(tmp_path):
    ins = SingleFileAmberSnapshotExtension()
    location = tmp_path / "tainted.ambr"
    location.write_text(
        "# serializer version: 0\n# name: snapshot\n  'value'\n# ---\n",
        encoding=TEXT_ENCODING,
    )

    with pytest.raises(TaintedSnapshotError) as exc_info:
        ins.read_snapshot_data_from_location(
            snapshot_location=str(location),
            snapshot_name="snapshot",
            session_id="tainted-single",
        )
    assert exc_info.value.snapshot_data == "'value'"


def test_read_snapshot_data_from_empty_file_returns_none(tmp_path):
    ins = SingleFileAmberSnapshotExtension()
    location = tmp_path / "empty_file.ambr"
    location.touch()
    snapshot_data = ins.read_snapshot_data_from_location(
        snapshot_location=str(location),
        snapshot_name="test_name",
        session_id="test_id",
    )
    assert snapshot_data is None


def test_interrupted_single_file_amber_write_preserves_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    location = tmp_path / "snapshot.ambr"
    seed = SnapshotCollection(location=str(location))
    seed.add(Snapshot(name="snapshot", data="'existing'"))
    AmberDataSerializer.write_file(seed, merge=False, file_lock=False)
    existing = location.read_text(encoding=TEXT_ENCODING)

    replacement = SnapshotCollection(location=str(location))
    replacement.add(Snapshot(name="snapshot", data="'replacement'"))
    monkeypatch.setattr(
        "syrupy.extensions.amber.serializer.replace_atomic",
        Mock(side_effect=OSError("replace failed")),
    )

    with pytest.raises(OSError, match="replace failed"):
        SingleFileAmberSnapshotExtension.write_snapshot_collection(
            snapshot_collection=replacement
        )

    assert location.read_text(encoding=TEXT_ENCODING) == existing
    _, tmp_sidecar = snapshot_write_sidecar_paths(location)
    assert not tmp_sidecar.exists()
