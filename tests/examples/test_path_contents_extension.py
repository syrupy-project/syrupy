"""
Example: Path contents snapshot extension

Snapshots file or directory *contents* (not Path object identity) via a custom
SingleFile text extension. Directories collapse into one sorted text manifest
so discovery and unused cleanup keep working — do not mirror a directory tree
under ``__snapshots__``.

Path *objects* (the path string itself) are already serialized by Amber and
JSON. Use this pattern only when you need to assert on file/directory contents.
"""

from collections.abc import Callable
from pathlib import Path

import pytest

from syrupy.extensions.single_file import (
    SingleFileSnapshotExtension,
    WriteMode,
)


class PathContentsSnapshotExtension(SingleFileSnapshotExtension):
    """Serialize a Path's file or directory contents into one snapshot file."""

    _write_mode = WriteMode.TEXT
    file_extension = "txt"
    # Optional predicate: return True to skip a path during directory walks.
    exclude: Callable[[Path], bool] | None = None

    def serialize(self, data, *, exclude=None, include=None, matcher=None) -> str:
        if not isinstance(data, Path):
            raise TypeError(
                f"PathContentsSnapshotExtension expects pathlib.Path, got {type(data)}"
            )
        if data.is_file():
            return self._serialize_file(data)
        if data.is_dir():
            return self._serialize_dir(data)
        raise ValueError(f"Path does not exist or is not a file/directory: {data}")

    @classmethod
    def _serialize_file(cls, path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return f"<binary file: {path.name}, {path.stat().st_size} bytes>\n"

    @classmethod
    def _serialize_dir(cls, root: Path) -> str:
        parts: list[str] = []
        paths = sorted(
            root.rglob("*"), key=lambda path: path.relative_to(root).as_posix()
        )
        for path in paths:
            if not path.is_file():
                continue
            if cls.exclude is not None and cls.exclude(path):
                continue
            rel = path.relative_to(root).as_posix()
            parts.append(f"=== {rel} ===\n{cls._serialize_file(path)}")
        return "\n".join(parts)


@pytest.fixture
def snapshot_path_contents(snapshot):
    return snapshot.use_extension(PathContentsSnapshotExtension)


def test_file_contents(snapshot_path_contents, tmp_path):
    file_path = tmp_path / "greeting.txt"
    file_path.write_text("hello syrupy\n", encoding="utf-8")
    assert file_path == snapshot_path_contents


def test_directory_contents_manifest(snapshot_path_contents, tmp_path):
    (tmp_path / "a.txt").write_text("alpha\n", encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "b.txt").write_text("beta\n", encoding="utf-8")
    (tmp_path / "skip.me").write_text("ignored\n", encoding="utf-8")

    class FilteredPathContents(PathContentsSnapshotExtension):
        exclude = staticmethod(lambda p: p.name.endswith(".me"))

    filtered = snapshot_path_contents.use_extension(FilteredPathContents)
    assert tmp_path == filtered
