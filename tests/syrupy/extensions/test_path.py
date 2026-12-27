import os
import re
import sys
from pathlib import Path, PurePosixPath

import pytest

from syrupy.extensions.path import (
    PathSnapshotError,
    PathSnapshotExtension,
)
from syrupy.filters import paths_include, props
from syrupy.matchers import path_type, path_value


@pytest.fixture
def extension():
    return PathSnapshotExtension()


@pytest.fixture
def snapshot_path(snapshot):
    return snapshot.use_extension(PathSnapshotExtension)


def test_serialize_file_normalizes_newlines(tmp_path, extension):
    target = tmp_path / "note.txt"
    target.write_bytes(b"line1\r\nline2\rline3\n")

    assert extension.serialize(target) == "line1\nline2\nline3\n"


def test_serialize_directory_sorted_manifest(tmp_path, extension):
    (tmp_path / "b.txt").write_text("beta\n", encoding="utf-8")
    (tmp_path / "a.txt").write_text("alpha\n", encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "c.txt").write_text("gamma", encoding="utf-8")

    assert extension.serialize(tmp_path) == (
        "=== a.txt ===\nalpha\n\n=== b.txt ===\nbeta\n\n=== nested/c.txt ===\ngamma"
    )


def test_serialize_directory_is_deterministic(tmp_path):
    extension = PathSnapshotExtension()
    first = tmp_path / "first"
    first.mkdir()
    (first / "z.txt").write_text("z\n", encoding="utf-8")
    (first / "a.txt").write_text("a\n", encoding="utf-8")
    (first / "m").mkdir()
    (first / "m" / "b.txt").write_text("b\n", encoding="utf-8")

    second = tmp_path / "second"
    second.mkdir()
    (second / "m").mkdir()
    (second / "m" / "b.txt").write_text("b\n", encoding="utf-8")
    (second / "a.txt").write_text("a\n", encoding="utf-8")
    (second / "z.txt").write_text("z\n", encoding="utf-8")

    assert extension.serialize(first) == extension.serialize(second)


def test_serialize_empty_directory_entries(tmp_path, extension):
    (tmp_path / "empty").mkdir()

    assert extension.serialize(tmp_path) == "=== empty/ ==="

    assert extension.serialize(tmp_path, exclude=props("empty")) == ""


def test_file_snapshot(snapshot_path, tmp_path):
    target = tmp_path / "generated.txt"
    target.write_text("hello syrupy\n", encoding="utf-8")

    assert target == snapshot_path


def test_directory_snapshot(snapshot_path, tmp_path):
    (tmp_path / "b.txt").write_text("beta\n", encoding="utf-8")
    (tmp_path / "a.txt").write_text("alpha\n", encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "c.txt").write_text("gamma\n", encoding="utf-8")

    assert tmp_path == snapshot_path


def test_include_and_exclude_filters(tmp_path, extension):
    (tmp_path / "keep.txt").write_text("keep\n", encoding="utf-8")
    (tmp_path / "skip.txt").write_text("skip\n", encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "keep.txt").write_text("nested keep\n", encoding="utf-8")
    (nested / "secret.txt").write_text("secret\n", encoding="utf-8")

    excluded = extension.serialize(tmp_path, exclude=props("skip.txt"))
    assert "skip.txt" not in excluded
    assert "keep.txt" in excluded
    assert "nested/secret.txt" in excluded

    included = extension.serialize(
        tmp_path,
        include=paths_include(["nested", "keep.txt"]),
    )
    assert included == "=== nested/keep.txt ===\nnested keep\n"

    def exclude_nested(*, prop, path):
        return not path and prop == "nested"

    no_nested = extension.serialize(tmp_path, exclude=exclude_nested)
    assert "nested" not in no_nested
    assert "keep.txt" in no_nested


def test_matcher_applies_to_file_contents(tmp_path, extension):
    target = tmp_path / "config.txt"
    target.write_text("version=123\nname=syrupy\n", encoding="utf-8")
    matcher = path_value(
        mapping={"config.txt": "version=123\nname=syrupy\n"},
        types=(str,),
        replacer=lambda data, match: (
            "version=<redacted>\nname=syrupy\n" if match else data
        ),
    )

    assert extension.serialize(target, matcher=matcher) == (
        "version=<redacted>\nname=syrupy\n"
    )


def test_matcher_applies_to_nested_directory_contents(tmp_path, extension):
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "a.txt").write_text("volatile\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("volatile\n", encoding="utf-8")
    matcher = path_type(
        mapping={"nested.a.txt": (str,)},
        replacer=lambda data, _: data.replace("volatile", "<value>"),
    )

    assert extension.serialize(tmp_path, matcher=matcher) == (
        "=== b.txt ===\nvolatile\n\n=== nested/a.txt ===\n<value>\n"
    )


def test_binary_file_error(tmp_path, extension):
    target = tmp_path / "image.png"
    target.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")

    with pytest.raises(PathSnapshotError, match="binary file 'image.png'"):
        extension.serialize(target)


def test_non_utf8_file_error(tmp_path, extension):
    target = tmp_path / "latin1.txt"
    target.write_bytes(b"caf\xe9")

    with pytest.raises(
        PathSnapshotError,
        match="binary or non-UTF-8 file 'latin1.txt'",
    ):
        extension.serialize(target)


def test_directory_binary_file_error(tmp_path, extension):
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")

    with pytest.raises(
        PathSnapshotError,
        match="binary file 'nested/image.png'",
    ):
        extension.serialize(tmp_path)


def test_unsupported_special_file_error(tmp_path, extension):
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFOs are not supported on this platform")
    pipe = tmp_path / "pipe"
    try:
        os.mkfifo(pipe)
    except OSError:
        pytest.skip("FIFOs are not supported on this platform")

    with pytest.raises(PathSnapshotError, match="Unsupported special file"):
        extension.serialize(pipe)


def test_unreadable_path_inspection_error(tmp_path, extension, monkeypatch):
    target = tmp_path / "note.txt"
    target.write_text("hello\n", encoding="utf-8")

    def deny_stat(self, *args, **kwargs):
        raise PermissionError("permission denied")

    monkeypatch.setattr(Path, "stat", deny_stat)

    with pytest.raises(PathSnapshotError, match="Unable to inspect path"):
        extension.serialize(target)


def test_unreadable_file_error(tmp_path, extension, monkeypatch):
    target = tmp_path / "note.txt"
    target.write_text("hello\n", encoding="utf-8")

    def deny_read(self):
        raise PermissionError("permission denied")

    monkeypatch.setattr(Path, "read_bytes", deny_read)

    with pytest.raises(PathSnapshotError, match="Unable to read 'note.txt'"):
        extension.serialize(target)


def test_unreadable_directory_error(tmp_path, extension, monkeypatch):
    def deny_list(self):
        raise PermissionError("permission denied")

    monkeypatch.setattr(Path, "iterdir", deny_list)

    with pytest.raises(PathSnapshotError, match="Unable to list directory"):
        extension.serialize(tmp_path)


def test_missing_path_error(tmp_path, extension):
    with pytest.raises(PathSnapshotError, match="does not exist"):
        extension.serialize(tmp_path / "missing.txt")


def test_invalid_input_types(tmp_path, extension):
    with pytest.raises(TypeError, match="concrete pathlib.Path"):
        extension.serialize(PurePosixPath("relative/path"))

    with pytest.raises(TypeError, match="expects a pathlib.Path"):
        extension.serialize("relative/path")


def test_symlink_entries_are_recorded_without_recursion(tmp_path, extension):
    (tmp_path / "target.txt").write_text("target\n", encoding="utf-8")
    try:
        (tmp_path / "link.txt").symlink_to("target.txt")
        (tmp_path / "loop").symlink_to(".", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not supported on this platform")

    assert extension.serialize(tmp_path) == (
        "=== link.txt -> target.txt ===\n"
        "=== loop -> . ===\n"
        "=== target.txt ===\n"
        "target\n"
    )

    assert extension.serialize(tmp_path / "link.txt") == "target\n"


def test_absolute_symlink_targets_are_normalized_or_rejected(tmp_path, extension):
    root = tmp_path / "root"
    root.mkdir()
    (root / "target.txt").write_text("target\n", encoding="utf-8")
    try:
        (root / "absolute.txt").symlink_to(root / "target.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not supported on this platform")

    assert extension.serialize(root) == (
        "=== absolute.txt -> target.txt ===\n=== target.txt ===\ntarget\n"
    )

    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    (root / "outside-link").symlink_to(outside)
    with pytest.raises(
        PathSnapshotError,
        match="absolute symlink target outside the snapshotted directory",
    ):
        extension.serialize(root)


def _strip_ansi(value):
    return re.sub(r"\x1b\[[0-9;]*m", "", value)


def test_diff_lines_plain_unified_fallback_without_pygments(monkeypatch):
    for env_var in ("NO_COLOR", "ANSI_COLORS_DISABLED"):
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setitem(sys.modules, "pygments", None)

    lines = list(
        PathSnapshotExtension().diff_lines(
            "alpha\ngamma\n",
            "alpha\nbeta\n",
        )
    )

    assert lines == [
        "--- snapshot",
        "+++ received",
        "@@ -1,2 +1,2 @@",
        " alpha",
        "-beta",
        "+gamma",
    ]


def test_diff_lines_highlighted_when_pygments_is_available(monkeypatch):
    pytest.importorskip("pygments")
    for env_var in ("NO_COLOR", "ANSI_COLORS_DISABLED"):
        monkeypatch.delenv(env_var, raising=False)

    lines = list(
        PathSnapshotExtension().diff_lines(
            "alpha\ngamma\n",
            "alpha\nbeta\n",
        )
    )

    assert any("\x1b[" in line for line in lines)
    assert _strip_ansi("\n".join(lines)) == (
        "--- snapshot\n+++ received\n@@ -1,2 +1,2 @@\n alpha\n-beta\n+gamma"
    )


def test_diff_lines_respects_disabled_color(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "true")

    lines = list(
        PathSnapshotExtension().diff_lines(
            "alpha\ngamma\n",
            "alpha\nbeta\n",
        )
    )

    assert all("\x1b[" not in line for line in lines)
    assert lines == [
        "--- snapshot",
        "+++ received",
        "@@ -1,2 +1,2 @@",
        " alpha",
        "-beta",
        "+gamma",
    ]


def test_diff_lines_falls_back_when_highlighting_fails(monkeypatch):
    pygments = pytest.importorskip("pygments")
    for env_var in ("NO_COLOR", "ANSI_COLORS_DISABLED"):
        monkeypatch.delenv(env_var, raising=False)

    def fail_highlight(*args, **kwargs):
        raise RuntimeError("highlighting failed")

    monkeypatch.setattr(pygments, "highlight", fail_highlight)

    lines = list(
        PathSnapshotExtension().diff_lines(
            "alpha\ngamma\n",
            "alpha\nbeta\n",
        )
    )

    assert all("\x1b[" not in line for line in lines)
    assert "-beta" in lines
    assert "+gamma" in lines


def test_diff_snapshots_is_plain(monkeypatch):
    for env_var in ("NO_COLOR", "ANSI_COLORS_DISABLED"):
        monkeypatch.delenv(env_var, raising=False)

    diff = PathSnapshotExtension().diff_snapshots(
        "alpha\ngamma\n",
        "alpha\nbeta\n",
    )

    assert "\x1b[" not in diff
    assert "-beta" in diff
    assert "+gamma" in diff
