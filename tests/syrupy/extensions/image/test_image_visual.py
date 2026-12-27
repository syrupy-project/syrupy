from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from syrupy.extensions.visual import VisualPNGSnapshotExtension


def _png_bytes(
    color: tuple[int, int, int, int], size: tuple[int, int] = (4, 4)
) -> bytes:
    buffer = BytesIO()
    Image.new("RGBA", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture
def red_png() -> bytes:
    return _png_bytes((255, 0, 0, 255))


@pytest.fixture
def green_png() -> bytes:
    return _png_bytes((0, 255, 0, 255))


@pytest.fixture
def nearly_red_png() -> bytes:
    return _png_bytes((250, 0, 0, 255))


def test_is_snapshot_location_excludes_sidecars():
    extension = VisualPNGSnapshotExtension()
    assert extension.is_snapshot_location(location="test_image.png") is True
    assert extension.is_snapshot_location(location="test_image.received.png") is False
    assert extension.is_snapshot_location(location="test_image.diff.png") is False


def test_matches_rejects_non_bytes(red_png: bytes):
    extension = VisualPNGSnapshotExtension()
    assert (
        extension.matches(serialized_data="not-bytes", snapshot_data=red_png) is False
    )
    assert (
        extension.matches(serialized_data=red_png, snapshot_data="not-bytes") is False
    )


def test_matches_without_snapshot_location_skips_sidecars(
    red_png: bytes, green_png: bytes
):
    extension = VisualPNGSnapshotExtension()
    assert extension.matches(serialized_data=red_png, snapshot_data=red_png) is True
    assert extension.matches(serialized_data=green_png, snapshot_data=red_png) is False


def test_matches_identical_deletes_sidecars(tmp_path: Path, red_png: bytes):
    snapshot_path = tmp_path / "test_case.png"
    snapshot_path.write_bytes(red_png)
    received = tmp_path / "test_case.received.png"
    diff = tmp_path / "test_case.diff.png"
    received.write_bytes(b"stale")
    diff.write_bytes(b"stale")

    extension = VisualPNGSnapshotExtension()
    extension._snapshot_location = str(snapshot_path)

    assert extension.matches(serialized_data=red_png, snapshot_data=red_png) is True
    assert not received.exists()
    assert not diff.exists()


def test_matches_mismatch_writes_sidecars(
    tmp_path: Path, red_png: bytes, green_png: bytes
):
    snapshot_path = tmp_path / "test_case.png"
    snapshot_path.write_bytes(red_png)

    extension = VisualPNGSnapshotExtension()
    extension._snapshot_location = str(snapshot_path)

    assert extension.matches(serialized_data=green_png, snapshot_data=red_png) is False

    received = tmp_path / "test_case.received.png"
    diff = tmp_path / "test_case.diff.png"
    assert received.read_bytes() == green_png
    assert diff.exists()
    assert Image.open(diff).size == (4, 4)


def test_matches_respects_max_diff_pixels(
    tmp_path: Path, red_png: bytes, green_png: bytes
):
    class TolerantVisualPNG(VisualPNGSnapshotExtension):
        max_diff_pixels = 16

    snapshot_path = tmp_path / "test_case.png"
    extension = TolerantVisualPNG()
    extension._snapshot_location = str(snapshot_path)

    assert extension.matches(serialized_data=green_png, snapshot_data=red_png) is True
    assert not (tmp_path / "test_case.received.png").exists()


def test_matches_threshold_allows_near_match(
    tmp_path: Path, red_png: bytes, nearly_red_png: bytes
):
    class LooseThreshold(VisualPNGSnapshotExtension):
        threshold = 0.5

    snapshot_path = tmp_path / "test_case.png"
    extension = LooseThreshold()
    extension._snapshot_location = str(snapshot_path)

    assert (
        extension.matches(serialized_data=nearly_red_png, snapshot_data=red_png) is True
    )


def test_write_snapshot_collection_clears_sidecars(tmp_path: Path, red_png: bytes):
    from syrupy.data import Snapshot, SnapshotCollection

    snapshot_path = tmp_path / "test_case.png"
    received = tmp_path / "test_case.received.png"
    diff = tmp_path / "test_case.diff.png"
    received.write_bytes(b"stale")
    diff.write_bytes(b"stale")

    collection = SnapshotCollection(location=str(snapshot_path))
    collection.add(Snapshot(name="test_case", data=red_png))
    VisualPNGSnapshotExtension.write_snapshot_collection(snapshot_collection=collection)

    assert snapshot_path.read_bytes() == red_png
    assert not received.exists()
    assert not diff.exists()


def test_size_mismatch_writes_sidecars(tmp_path: Path, red_png: bytes):
    other = _png_bytes((255, 0, 0, 255), size=(8, 8))
    snapshot_path = tmp_path / "test_case.png"
    snapshot_path.write_bytes(red_png)

    extension = VisualPNGSnapshotExtension()
    extension._snapshot_location = str(snapshot_path)

    assert extension.matches(serialized_data=other, snapshot_data=red_png) is False
    assert (tmp_path / "test_case.received.png").read_bytes() == other
    assert (tmp_path / "test_case.diff.png").exists()


def test_missing_deps_import_error(monkeypatch: pytest.MonkeyPatch):
    import builtins
    import importlib
    import sys

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name in {"PIL", "PIL.Image", "pixelmatch"} or name.startswith("PIL."):
            raise ImportError(f"No module named '{name}'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    sys.modules.pop("syrupy.extensions.visual", None)
    try:
        with pytest.raises(ImportError, match=r"syrupy\[visual\]"):
            importlib.import_module("syrupy.extensions.visual")
    finally:
        monkeypatch.undo()
        sys.modules.pop("syrupy.extensions.visual", None)
        importlib.import_module("syrupy.extensions.visual")
