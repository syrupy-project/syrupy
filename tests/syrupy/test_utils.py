import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from syrupy.exceptions import FailedToLoadModuleMember
from syrupy.utils import (
    _initialize_lock_file,
    _lock_region_ready,
    cleanup_snapshot_write_sidecars,
    compress_json,
    decompress_json,
    exclusive_file_lock,
    import_module_member,
    is_snapshot_write_sidecar,
    open_with_permission_retry,
    qdiff,
    replace_atomic,
    set_snapshot_file_lock,
    should_use_snapshot_file_lock,
    snapshot_write_sidecar_paths,
    walk_snapshot_dir,
    warn_incomplete_worker_reports,
    warn_selected_collected_mismatch,
    xdist_numprocesses,
)


def makefiles(testdir, filetree, root=""):
    for filename, contents in filetree.items():
        filepath = Path(root).joinpath(filename)
        if isinstance(contents, dict):
            testdir.mkdir(filepath)
            makefiles(testdir, contents, str(filepath))
        else:
            name, ext = str(filepath.with_name(filepath.stem)), filepath.suffix
            testdir.makefile(ext, **{name: contents})


@pytest.fixture
def testfiles(testdir):
    filetree = {
        "file1.txt": "file1",
        "file2.txt": "file2",
        "__snapshot__": {
            "wrong_snapfile1.ambr": "",
            "wrong_snapfolder": {"wrong_snapfile2.svg": "<svg></svg>"},
        },
        "__snapshots__": {
            "snapfile1.ambr": "",
            "snapfolder": {"snapfile2.svg": "<svg></svg>"},
        },
    }
    makefiles(testdir, filetree)
    return filetree, testdir


def test_walk_dir_skips_non_snapshot_path(testfiles):
    _, testdir = testfiles
    snap_folder = Path("__snapshots__")
    assert {
        str(Path(p).relative_to(Path.cwd()))
        for p in walk_snapshot_dir(Path(testdir.tmpdir).joinpath(snap_folder))
    } == {
        str(snap_folder.joinpath("snapfile1.ambr")),
        str(snap_folder.joinpath("snapfolder", "snapfile2.svg")),
    }


def test_walk_dir_ignores_ignored_extensions(testdir):
    filetree = {
        "file1.txt": "file1",
        "file2.txt": "file2",
        "__snapshots__": {
            "snapfile1.ambr": "",
            "snapfile1.ambr.dvc": "",
            "snapfolder": {"snapfile2.svg": "<svg></svg>"},
        },
    }
    makefiles(testdir, filetree)

    discovered_files = {
        str(Path(p).relative_to(Path.cwd()))
        for p in walk_snapshot_dir(
            Path(testdir.tmpdir).joinpath("__snapshots__"), ignore_extensions=["dvc"]
        )
    }

    assert discovered_files == {
        str(Path("__snapshots__").joinpath("snapfile1.ambr")),
        str(Path("__snapshots__").joinpath("snapfolder", "snapfile2.svg")),
    }

    assert (
        str(Path("__snapshots__").joinpath("snapfile1.ambr.dvc"))
        not in discovered_files
    )


def test_walk_dir_skips_write_sidecars(testdir):
    snap_dir = Path(testdir.tmpdir).joinpath("__snapshots__")
    snap_dir.mkdir()
    (snap_dir / "snapfile1.ambr").write_text("")
    (snap_dir / "snapfile1.ambr.lock").write_text("")
    (snap_dir / "snapfile1.ambr.tmp").write_text("")
    (snap_dir / "photo.tmp").write_text("")
    (snap_dir / "data.lock").write_text("")

    discovered_files = {
        str(Path(p).relative_to(Path(testdir.tmpdir)))
        for p in walk_snapshot_dir(snap_dir)
    }

    assert discovered_files == {
        str(Path("__snapshots__").joinpath("snapfile1.ambr")),
        str(Path("__snapshots__").joinpath("photo.tmp")),
        str(Path("__snapshots__").joinpath("data.lock")),
    }


def test_walk_dir_skips_single_file_write_temps(testdir):
    """Leading-dot ``.syrupy-*.tmp`` temps must not be treated as snapshots."""
    snap_dir = Path(testdir.tmpdir).joinpath("__snapshots__")
    snap_dir.mkdir()
    (snap_dir / "snap.raw").write_bytes(b"ok")
    (snap_dir / ".syrupy-abc123.tmp").write_bytes(b"orphan")

    discovered_files = {Path(p).name for p in walk_snapshot_dir(snap_dir)}

    assert discovered_files == {"snap.raw"}


def test_cleanup_removes_amber_and_single_file_write_temps(tmp_path: Path) -> None:
    snap = tmp_path / "snap.raw"
    snap.write_bytes(b"ok")
    lock_path, amber_tmp = snapshot_write_sidecar_paths(snap)
    lock_path.write_text("", encoding="utf-8")
    amber_tmp.write_bytes(b"amber-orphan")
    single_file_tmp = tmp_path / ".syrupy-orphan.tmp"
    single_file_tmp.write_bytes(b"single-file-orphan")
    unrelated = tmp_path / "keep.raw"
    unrelated.write_bytes(b"keep")

    cleanup_snapshot_write_sidecars(snap)

    assert snap.read_bytes() == b"ok"
    assert unrelated.read_bytes() == b"keep"
    assert not lock_path.exists()
    assert not amber_tmp.exists()
    assert not single_file_tmp.exists()


def test_cleanup_skips_impossible_amber_sidecars_for_max_length_names(
    tmp_path: Path,
) -> None:
    """
    Max-length single-file names never use ``{name}.lock`` / ``{name}.tmp``.

    Cleanup must still remove short ``.syrupy-*.tmp`` orphans without attempting
    an ``ENAMETOOLONG`` unlink on the amber-style sidecar spellings.
    """
    long_name = "a" * 255
    snap = tmp_path / long_name
    snap.write_bytes(b"ok")
    single_file_tmp = tmp_path / ".syrupy-orphan.tmp"
    single_file_tmp.write_bytes(b"leftover")

    cleanup_snapshot_write_sidecars(snap)

    assert snap.read_bytes() == b"ok"
    assert not single_file_tmp.exists()


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("snap.ambr.lock", True),
        ("snap.ambr.tmp", True),
        ("photo.tmp", False),
        ("data.lock", False),
        ("snap.ambr", False),
    ],
)
def test_is_snapshot_write_sidecar(name: str, expected: bool) -> None:
    assert is_snapshot_write_sidecar(name) is expected


def test_open_with_permission_retry_retries_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "snap.ambr"
    path.write_text("ok", encoding="utf-8")
    calls = {"n": 0}
    real_open = open

    def flaky(file, *args, **kwargs):
        if Path(file) == path:
            calls["n"] += 1
            if calls["n"] < 3:
                raise PermissionError("busy")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", flaky)
    monkeypatch.setattr("syrupy.utils.time.sleep", lambda _seconds: None)

    with open_with_permission_retry(path, encoding="utf-8") as handle:
        assert handle.read() == "ok"
    assert calls["n"] == 3


def test_open_with_permission_retry_raises_after_exhausted_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "snap.ambr"
    path.write_text("ok", encoding="utf-8")

    real_open = open

    def busy(file, *args, **kwargs):
        if Path(file) == path:
            raise PermissionError("busy")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", busy)
    monkeypatch.setattr("syrupy.utils.time.sleep", lambda _seconds: None)

    with (
        pytest.raises(PermissionError, match="busy"),
        open_with_permission_retry(path, encoding="utf-8"),
    ):
        pass


def test_replace_atomic_retries_permission_error(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "file.tmp"
    dst = tmp_path / "file"
    src.write_text("new", encoding="utf-8")
    dst.write_text("old", encoding="utf-8")

    calls = {"n": 0}
    real_replace = __import__("os").replace

    def flaky(source, destination):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("busy")
        real_replace(source, destination)

    monkeypatch.setattr("syrupy.utils.os.replace", flaky)
    monkeypatch.setattr("syrupy.utils.time.sleep", lambda _seconds: None)

    replace_atomic(src, dst)
    assert dst.read_text(encoding="utf-8") == "new"
    assert calls["n"] == 3


def test_replace_atomic_raises_after_exhausted_retries(
    tmp_path: Path, monkeypatch
) -> None:
    src = tmp_path / "file.tmp"
    dst = tmp_path / "file"
    src.write_text("new", encoding="utf-8")
    dst.write_text("old", encoding="utf-8")

    monkeypatch.setattr(
        "syrupy.utils.os.replace",
        lambda _src, _dst: (_ for _ in ()).throw(PermissionError("busy")),
    )
    monkeypatch.setattr("syrupy.utils.time.sleep", lambda _seconds: None)

    with pytest.raises(OSError, match="after retries"):
        replace_atomic(src, dst)


def test_replace_atomic_wraps_non_permission_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "file.tmp"
    dst = tmp_path / "file"
    src.write_text("new", encoding="utf-8")
    dst.write_text("old", encoding="utf-8")

    monkeypatch.setattr(
        "syrupy.utils.os.replace",
        lambda _src, _dst: (_ for _ in ()).throw(FileNotFoundError("gone")),
    )

    with pytest.raises(OSError, match="Failed to atomically replace") as exc_info:
        replace_atomic(src, dst)

    assert isinstance(exc_info.value.__cause__, FileNotFoundError)
    assert dst.read_text(encoding="utf-8") == "old"


def test_exclusive_file_lock_respects_timeout(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "snap.ambr"
    path.write_text("data", encoding="utf-8")
    lock_path, _ = snapshot_write_sidecar_paths(path)

    # Hold the lock in this process so the nested acquire times out.
    with exclusive_file_lock(path, timeout=5.0):
        monkeypatch.setattr("syrupy.utils.time.sleep", lambda _seconds: None)
        # Force the deadline check to fire immediately on the first contention.
        monotonic_values = iter([0.0, 100.0])
        monkeypatch.setattr(
            "syrupy.utils.time.monotonic", lambda: next(monotonic_values, 100.0)
        )
        with (
            pytest.raises(TimeoutError, match="Timed out after 0s"),
            exclusive_file_lock(path, timeout=0.0),
        ):
            pass

    assert lock_path.exists()


def test_exclusive_file_lock_waits_until_holder_releases(tmp_path: Path) -> None:
    path = tmp_path / "snap.ambr"
    path.write_text("data", encoding="utf-8")
    holding = threading.Event()
    release = threading.Event()

    def hold_lock() -> None:
        with exclusive_file_lock(path, timeout=5.0):
            holding.set()
            release.wait(5.0)

    holder = threading.Thread(target=hold_lock)
    holder.start()
    try:
        assert holding.wait(5.0)
        releaser = threading.Timer(0.05, release.set)
        releaser.start()
        with exclusive_file_lock(path, timeout=5.0):
            assert path.read_text(encoding="utf-8") == "data"
        releaser.join()
    finally:
        release.set()
        holder.join()


def test_exclusive_file_lock_uses_rplus_not_append(tmp_path: Path) -> None:
    path = tmp_path / "snap.ambr"
    path.write_text("data", encoding="utf-8")
    lock_path, _ = snapshot_write_sidecar_paths(path)

    with exclusive_file_lock(path, timeout=5.0):
        pass

    # Lock file is a single initialized byte (not append-grown).
    assert lock_path.read_bytes() == b"\0"


def _windows_lock_violation() -> PermissionError:
    """Simulate ERROR_LOCK_VIOLATION from a mandatory-lock write conflict."""
    err = PermissionError(13, "Permission denied")
    err.winerror = 33
    return err


def test_exclusive_file_lock_initializes_empty_lock_file(tmp_path: Path) -> None:
    path = tmp_path / "snap.ambr"
    path.write_text("data", encoding="utf-8")
    lock_path, _ = snapshot_write_sidecar_paths(path)
    lock_path.write_bytes(b"")

    with exclusive_file_lock(path, timeout=5.0):
        pass

    assert lock_path.read_bytes() == b"\0"


def test_exclusive_file_lock_repairs_non_sentinel_lock_file(tmp_path: Path) -> None:
    path = tmp_path / "snap.ambr"
    path.write_text("data", encoding="utf-8")
    lock_path, _ = snapshot_write_sidecar_paths(path)
    lock_path.write_bytes(b"x")

    with exclusive_file_lock(path, timeout=5.0):
        pass

    assert lock_path.read_bytes() == b"\0"


def test_exclusive_file_lock_retries_sentinel_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "snap.ambr"
    path.write_text("data", encoding="utf-8")
    lock_path, _ = snapshot_write_sidecar_paths(path)
    real_write = os.write
    writes = {"n": 0}

    def flaky_write(fd: int, data: bytes) -> int:
        writes["n"] += 1
        if writes["n"] == 1 and data == b"\0":
            raise _windows_lock_violation()
        return real_write(fd, data)

    monkeypatch.setattr("syrupy.utils.os.write", flaky_write)
    monkeypatch.setattr("syrupy.utils.time.sleep", lambda _seconds: None)

    with exclusive_file_lock(path, timeout=5.0):
        pass

    assert writes["n"] >= 2
    assert lock_path.read_bytes() == b"\0"


def test_exclusive_file_lock_times_out_when_sentinel_write_is_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "snap.ambr"
    path.write_text("data", encoding="utf-8")
    lock_path, _ = snapshot_write_sidecar_paths(path)
    lock_path.write_bytes(b"")

    def deny_write(_fd: int, _data: bytes) -> int:
        raise _windows_lock_violation()

    monkeypatch.setattr("syrupy.utils.os.write", deny_write)
    monkeypatch.setattr("syrupy.utils.time.sleep", lambda _seconds: None)
    monotonic_values = iter([0.0, 0.0, 100.0])
    monkeypatch.setattr(
        "syrupy.utils.time.monotonic", lambda: next(monotonic_values, 100.0)
    )

    with (
        pytest.raises(TimeoutError, match="Timed out after 1s"),
        exclusive_file_lock(path, timeout=1.0),
    ):
        pass

    assert lock_path.read_bytes() == b""


def test_exclusive_file_lock_raises_non_lock_permission_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "snap.ambr"
    path.write_text("data", encoding="utf-8")
    lock_path, _ = snapshot_write_sidecar_paths(path)
    lock_path.write_bytes(b"")

    def deny_write(_fd: int, _data: bytes) -> int:
        # Access denied (winerror 5), not a lock conflict — must not retry to timeout.
        err = PermissionError(13, "Permission denied")
        err.winerror = 5
        raise err

    monkeypatch.setattr("syrupy.utils.os.write", deny_write)

    with (
        pytest.raises(PermissionError),
        exclusive_file_lock(path, timeout=5.0),
    ):
        pass


def test_warn_selected_collected_mismatch() -> None:
    with pytest.warns(UserWarning, match="missing from collected items"):
        warn_selected_collected_mismatch(
            ["a::test", "b::test"],
            {"a::test"},
        )


def test_warn_incomplete_worker_reports() -> None:
    with pytest.warns(UserWarning, match="received 1 of 2 xdist worker"):
        warn_incomplete_worker_reports(received=1, expected=2)


def test_set_snapshot_file_lock_timeout_context() -> None:
    from syrupy.utils import snapshot_file_lock_timeout

    set_snapshot_file_lock(True, timeout=12.5)
    try:
        assert snapshot_file_lock_timeout() == 12.5
    finally:
        set_snapshot_file_lock(False, timeout=60.0)


def test_should_use_snapshot_file_lock_under_xdist() -> None:
    from types import SimpleNamespace

    def _config(*, xdist: bool, numprocesses) -> SimpleNamespace:
        plugins = {"xdist", "xdist.plugin"} if xdist else set()
        return SimpleNamespace(
            option=SimpleNamespace(numprocesses=numprocesses),
            pluginmanager=SimpleNamespace(hasplugin=lambda name: name in plugins),
        )

    assert not should_use_snapshot_file_lock(_config(xdist=False, numprocesses=None))
    assert not should_use_snapshot_file_lock(_config(xdist=True, numprocesses=0))
    assert not should_use_snapshot_file_lock(_config(xdist=True, numprocesses=None))
    assert should_use_snapshot_file_lock(_config(xdist=True, numprocesses=2))
    assert should_use_snapshot_file_lock(_config(xdist=True, numprocesses="auto"))


def test_xdist_numprocesses_honors_maxprocesses() -> None:
    from types import SimpleNamespace

    def _config(*, numprocesses, maxprocesses=None) -> SimpleNamespace:
        return SimpleNamespace(
            option=SimpleNamespace(
                numprocesses=numprocesses, maxprocesses=maxprocesses
            ),
            pluginmanager=SimpleNamespace(
                hasplugin=lambda name: name in {"xdist", "xdist.plugin"}
            ),
        )

    # xdist leaves the uncapped auto count on numprocesses; cap matches workers.
    assert xdist_numprocesses(_config(numprocesses=12, maxprocesses=4)) == 4
    assert xdist_numprocesses(_config(numprocesses=4, maxprocesses=2)) == 2
    assert xdist_numprocesses(_config(numprocesses=4, maxprocesses=1)) == 1
    assert xdist_numprocesses(_config(numprocesses=4)) == 4
    assert xdist_numprocesses(_config(numprocesses="auto", maxprocesses=1)) == 1
    assert xdist_numprocesses(_config(numprocesses=0, maxprocesses=2)) is None


def test_compress_json_roundtrip() -> None:
    payload = {"used": {"/tmp/a.ambr": ["test_a"]}, "n": 2}
    encoded = compress_json(payload)
    assert isinstance(encoded, bytes)
    assert decompress_json(encoded) == payload


def dummy_member():
    return 123


def test_import_module_member_imports_member():
    imported_member = import_module_member(f"{__name__}.dummy_member")
    assert imported_member() == 123


@pytest.mark.parametrize(
    "path",
    [
        "dummy_member",
        f"{__name__}badpath.dummy_member",
        f"{__name__}.dummy_memberbadmember",
    ],
)
def test_import_module_member_with_bad_path_raises_exception(path):
    with pytest.raises(FailedToLoadModuleMember):
        import_module_member(path)


def _xdist_config(*, numprocesses, maxprocesses=None) -> SimpleNamespace:
    return SimpleNamespace(
        option=SimpleNamespace(numprocesses=numprocesses, maxprocesses=maxprocesses),
        pluginmanager=SimpleNamespace(
            hasplugin=lambda name: name in {"xdist", "xdist.plugin"}
        ),
    )


@pytest.mark.parametrize("numprocesses", ["bogus", object()])
def test_xdist_numprocesses_treats_invalid_values_as_multi_worker(
    numprocesses: object,
) -> None:
    assert xdist_numprocesses(_xdist_config(numprocesses=numprocesses)) == 2


def test_xdist_numprocesses_rejects_negative_counts() -> None:
    assert xdist_numprocesses(_xdist_config(numprocesses=-1)) is None


def test_should_use_snapshot_file_lock_on_xdist_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
    assert should_use_snapshot_file_lock(_xdist_config(numprocesses=None))


def test_lock_region_ready_handles_unreadable_lock_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "snap.ambr.lock"
    lock_path.write_bytes(b"\0")

    def broken_stat(self: Path, *args: object, **kwargs: object) -> os.stat_result:
        raise OSError("stat failed")

    monkeypatch.setattr(Path, "stat", broken_stat)
    assert _lock_region_ready(lock_path) is False
    monkeypatch.undo()

    def broken_open(*_args: object, **_kwargs: object) -> None:
        raise OSError("locked region")

    monkeypatch.setattr("builtins.open", broken_open)
    assert _lock_region_ready(lock_path) is True


def test_initialize_lock_file_is_noop_when_sentinel_already_present(
    tmp_path: Path,
) -> None:
    lock_path = tmp_path / "snap.ambr.lock"
    lock_path.write_bytes(b"\0")

    _initialize_lock_file(lock_path)

    assert lock_path.read_bytes() == b"\0"


def test_initialize_lock_file_returns_when_raced_file_disappears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "snap.ambr.lock"
    lock_path.write_bytes(b"")

    def raced_open(path: str, flags: int, *args: object) -> int:
        if flags & os.O_EXCL:
            raise FileExistsError
        raise FileNotFoundError

    monkeypatch.setattr("syrupy.utils.os.open", raced_open)

    _initialize_lock_file(lock_path)

    assert lock_path.read_bytes() == b""


def test_initialize_lock_file_leaves_windows_locked_region_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "snap.ambr.lock"
    lock_path.write_bytes(b"\0held")

    monkeypatch.setattr(
        "syrupy.utils.os.read",
        lambda _fd, _n: (_ for _ in ()).throw(PermissionError("locked")),
    )

    _initialize_lock_file(lock_path)

    assert lock_path.read_bytes() == b"\0held"


class _WindowsOsProxy:
    """Expose ``os.name == 'nt'`` to syrupy without changing pathlib."""

    name = "nt"

    def __getattr__(self, item: str):
        return getattr(os, item)


def _install_windows_lock_mocks(
    monkeypatch: pytest.MonkeyPatch, locking
) -> list[tuple[int, int]]:
    calls: list[tuple[int, int]] = []

    def tracked_locking(fd: int, mode: int, nbytes: int) -> None:
        calls.append((mode, nbytes))
        locking(fd, mode, nbytes)

    monkeypatch.setattr("syrupy.utils.os", _WindowsOsProxy())
    monkeypatch.setitem(
        sys.modules,
        "msvcrt",
        SimpleNamespace(LK_NBLCK=1, LK_UNLCK=2, locking=tracked_locking),
    )
    return calls


def test_windows_exclusive_file_lock_acquires_and_releases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syrupy.utils import _acquire_exclusive_lock, _release_exclusive_lock

    lock_path = tmp_path / "snap.ambr.lock"
    lock_path.write_bytes(b"\0")
    calls = _install_windows_lock_mocks(monkeypatch, lambda *_args: None)

    with open(lock_path, "r+b") as lock_file:
        _acquire_exclusive_lock(
            lock_file,
            tmp_path / "snap.ambr",
            timeout=5.0,
            deadline=10**12,
        )
        _release_exclusive_lock(lock_file)

    assert calls == [(1, 1), (2, 1)]


def test_windows_exclusive_file_lock_times_out_when_locking_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syrupy.utils import _acquire_exclusive_lock

    lock_path = tmp_path / "snap.ambr.lock"
    lock_path.write_bytes(b"\0")
    _install_windows_lock_mocks(
        monkeypatch, lambda *_args: (_ for _ in ()).throw(OSError("busy"))
    )
    monkeypatch.setattr("syrupy.utils.time.sleep", lambda _seconds: None)
    monotonic_values = iter([100.0])
    monkeypatch.setattr(
        "syrupy.utils.time.monotonic", lambda: next(monotonic_values, 100.0)
    )

    with (
        open(lock_path, "r+b") as lock_file,
        pytest.raises(TimeoutError, match="Timed out after 1s"),
    ):
        _acquire_exclusive_lock(
            lock_file,
            tmp_path / "snap.ambr",
            timeout=1.0,
            deadline=0.0,
        )


def test_windows_exclusive_file_lock_retries_until_sentinel_is_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syrupy.utils import _acquire_exclusive_lock, _release_exclusive_lock

    lock_path = tmp_path / "snap.ambr.lock"
    lock_path.write_bytes(b"\0")
    reads = {"n": 0}
    calls = _install_windows_lock_mocks(monkeypatch, lambda *_args: None)
    monkeypatch.setattr("syrupy.utils.time.sleep", lambda _seconds: None)

    with open(lock_path, "r+b") as lock_file:
        real_read = lock_file.read

        def flaky_read(size: int) -> bytes:
            reads["n"] += 1
            if reads["n"] == 1:
                return b""
            return real_read(size)

        lock_file.read = flaky_read  # type: ignore[method-assign]
        _acquire_exclusive_lock(
            lock_file,
            tmp_path / "snap.ambr",
            timeout=5.0,
            deadline=10**12,
        )
        _release_exclusive_lock(lock_file)

    assert reads["n"] >= 2
    assert calls == [(1, 1), (2, 1)]


def test_qdiff_shows_first_difference_beyond_line_and_width_limits() -> None:
    lines_a = [f"line{i}\n" for i in range(20)]
    lines_b = list(lines_a)
    lines_a[10] = "x" * 100 + "A" + "y" * 100 + "\n"
    lines_b[10] = "x" * 100 + "B" + "y" * 100 + "\n"

    diff = "".join(qdiff(lines_a, lines_b, line_diff_limit=2, line_size_limit=10))

    assert "- ..." in diff
    assert "A" in diff
    assert "B" in diff
