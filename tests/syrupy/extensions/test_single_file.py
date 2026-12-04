from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from syrupy.data import (
    Snapshot,
    SnapshotCollection,
)
from syrupy.extensions.single_file import (
    SingleFileSnapshotExtension,
    WriteMode,
)

if TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion


@pytest.fixture
def snapshot_single(snapshot):
    return snapshot.use_extension(SingleFileSnapshotExtension)


class SingleFileUTF8SnapshotExtension(SingleFileSnapshotExtension):
    _write_mode = WriteMode.TEXT


@pytest.fixture
def snapshot_utf8(snapshot):
    return snapshot.use_extension(SingleFileUTF8SnapshotExtension)


def test_does_not_write_non_binary(testdir, snapshot_single: "SnapshotAssertion"):
    snapshot_collection = SnapshotCollection(
        location=str(Path(testdir.tmpdir).joinpath("snapshot_collection.raw")),
    )
    snapshot_collection.add(Snapshot(name="snapshot_name", data="non binary data"))
    with pytest.raises(TypeError, match="Expected 'bytes', got 'str'"):
        snapshot_single.extension.write_snapshot_collection(
            snapshot_collection=snapshot_collection
        )
    assert not Path(snapshot_collection.location).exists()


@pytest.mark.parametrize(
    ("extension_class", "existing", "replacement"),
    [
        (SingleFileSnapshotExtension, b"existing", b"replacement"),
        (SingleFileUTF8SnapshotExtension, "existing", "replacement"),
    ],
)
def test_interrupted_write_preserves_existing_snapshot(
    testdir, monkeypatch, extension_class, existing, replacement
):
    location = Path(testdir.tmpdir) / "snapshot.data"
    location.write_bytes(existing if isinstance(existing, bytes) else existing.encode())
    snapshot_collection = SnapshotCollection(location=str(location))
    snapshot_collection.add(Snapshot(name="snapshot", data=replacement))
    real_temporary_file = NamedTemporaryFile

    class InterruptedWrite:
        def __init__(self, file):
            self.file = file

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.file.close()

        @property
        def name(self):
            return self.file.name

        def write(self, data):
            self.file.write(data[:1])
            raise OSError("interrupted")

    monkeypatch.setattr(
        "syrupy.extensions.single_file.NamedTemporaryFile",
        lambda *args, **kwargs: InterruptedWrite(real_temporary_file(*args, **kwargs)),
    )

    with pytest.raises(OSError, match="interrupted"):
        extension_class.write_snapshot_collection(
            snapshot_collection=snapshot_collection
        )

    expected = existing if isinstance(existing, bytes) else existing.encode()
    assert location.read_bytes() == expected
    assert not list(location.parent.glob(".syrupy-*.tmp"))


@pytest.mark.parametrize(
    ("extension_class", "data"),
    [
        (SingleFileSnapshotExtension, b"replacement"),
        (SingleFileUTF8SnapshotExtension, "replacement"),
    ],
)
def test_successful_write_replaces_snapshot(testdir, extension_class, data):
    location = Path(testdir.tmpdir) / "snapshot.data"
    location.write_bytes(b"existing")
    snapshot_collection = SnapshotCollection(location=str(location))
    snapshot_collection.add(Snapshot(name="snapshot", data=data))

    extension_class.write_snapshot_collection(snapshot_collection=snapshot_collection)

    expected = data if isinstance(data, bytes) else data.encode()
    assert location.read_bytes() == expected
    assert not list(location.parent.glob(".syrupy-*.tmp"))


def test_failed_replacement_preserves_existing_snapshot(testdir, monkeypatch):
    location = Path(testdir.tmpdir) / "snapshot.raw"
    location.write_bytes(b"existing")
    snapshot_collection = SnapshotCollection(location=str(location))
    snapshot_collection.add(Snapshot(name="snapshot", data=b"replacement"))
    monkeypatch.setattr(
        "syrupy.extensions.single_file.replace_atomic",
        Mock(side_effect=OSError("replace failed")),
    )

    with pytest.raises(OSError, match="replace failed"):
        SingleFileSnapshotExtension.write_snapshot_collection(
            snapshot_collection=snapshot_collection
        )

    assert location.read_bytes() == b"existing"
    assert not list(location.parent.glob(".syrupy-*.tmp"))


def test_interrupted_new_snapshot_is_not_created(testdir, monkeypatch):
    location = Path(testdir.tmpdir) / "snapshot.raw"
    snapshot_collection = SnapshotCollection(location=str(location))
    snapshot_collection.add(Snapshot(name="snapshot", data=b"replacement"))
    real_temporary_file = NamedTemporaryFile

    def interrupted_temporary_file(*args, **kwargs):
        file = real_temporary_file(*args, **kwargs)
        file.write = Mock(side_effect=OSError("interrupted"))
        return file

    monkeypatch.setattr(
        "syrupy.extensions.single_file.NamedTemporaryFile",
        interrupted_temporary_file,
    )

    with pytest.raises(OSError, match="interrupted"):
        SingleFileSnapshotExtension.write_snapshot_collection(
            snapshot_collection=snapshot_collection
        )

    assert not location.exists()
    assert not list(location.parent.glob(".syrupy-*.tmp"))


def test_successive_writes_use_unique_temporary_files(testdir, monkeypatch):
    location = Path(testdir.tmpdir) / "snapshot.raw"
    temporary_names: list[str] = []
    real_temporary_file = NamedTemporaryFile

    def recording_temporary_file(*args, **kwargs):
        file = real_temporary_file(*args, **kwargs)
        temporary_names.append(file.name)
        return file

    monkeypatch.setattr(
        "syrupy.extensions.single_file.NamedTemporaryFile",
        recording_temporary_file,
    )

    for data in (b"first", b"second"):
        snapshot_collection = SnapshotCollection(location=str(location))
        snapshot_collection.add(Snapshot(name="snapshot", data=data))
        SingleFileSnapshotExtension.write_snapshot_collection(
            snapshot_collection=snapshot_collection
        )

    assert temporary_names[0] != temporary_names[1]
    assert Path(temporary_names[0]).parent == location.parent
    assert Path(temporary_names[1]).parent == location.parent
    assert location.read_bytes() == b"second"
    assert not list(location.parent.glob(".syrupy-*.tmp"))


class TestClass:
    def test_class_method_name(self, snapshot_single):
        assert snapshot_single == b"this is in a test class"

    @pytest.mark.parametrize("content", [b"x", b"y", b"z"])
    def test_class_method_parametrized(self, snapshot_single, content):
        assert snapshot_single == content


def test_underscore(snapshot_single):
    assert snapshot_single == b"apple"


def test_____underscore(snapshot_single):
    assert snapshot_single == b"orange"


@pytest.mark.parametrize(
    "content", [b"", b"_", b"a?", b"space space", b".123~!@#$%^&*()/[]{}|"]
)
def test_special_characters(snapshot_single, content):
    assert snapshot_single == content


@pytest.mark.parametrize("content", ["greek ῴ"])
def test_unicode(snapshot_utf8, content):
    assert snapshot_utf8 == content
