import json
import os
import time
import warnings
import zlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from difflib import ndiff
from gettext import gettext
from importlib import import_module
from pathlib import Path
from typing import (
    Any,
)

from .constants import (
    DIFF_LINE_COUNT_LIMIT,
    DIFF_LINE_WIDTH_LIMIT,
    SYMBOL_ELLIPSIS,
)
from .exceptions import FailedToLoadModuleMember

# Set from SnapshotSession via config.option (see session.start/finish).
_snapshot_file_lock: ContextVar[bool] = ContextVar(
    "syrupy_snapshot_file_lock", default=False
)
_DEFAULT_FILE_LOCK_TIMEOUT_SECONDS = 60.0
_snapshot_file_lock_timeout: ContextVar[float] = ContextVar(
    "syrupy_snapshot_file_lock_timeout", default=_DEFAULT_FILE_LOCK_TIMEOUT_SECONDS
)


def is_xdist_worker() -> bool:
    worker_name = os.getenv("PYTEST_XDIST_WORKER")
    return bool(worker_name and worker_name != "master")


def xdist_numprocesses(config: Any) -> int | None:
    """
    Effective xdist worker count from config, if xdist is distributing work.

    Returns ``None`` when xdist is not active (or ``-n 0`` / unset).
    ``auto`` / ``logical`` are treated as multi-worker (``> 1``).

    Honors ``--maxprocesses`` when set. xdist leaves the uncapped auto count on
    ``option.numprocesses`` and only applies the cap when spawning workers, so
    callers that need the real worker count must apply it here.
    """
    if not (
        config.pluginmanager.hasplugin("xdist")
        or config.pluginmanager.hasplugin("xdist.plugin")
    ):
        return None
    numprocesses = getattr(config.option, "numprocesses", None)
    if numprocesses is None or numprocesses == 0:
        return None
    if isinstance(numprocesses, str):
        # "auto", "logical", etc. — assume concurrent workers.
        value = 2
    else:
        try:
            value = int(numprocesses)
        except (TypeError, ValueError):
            value = 2
        if value <= 0:
            return None

    max_processes = getattr(config.option, "maxprocesses", None)
    if max_processes:
        value = min(value, max_processes)
    return value if value > 0 else None


def compress_json(data: Any) -> bytes:
    """JSON-encode ``data`` and zlib-compress for xdist workeroutput payloads.

    Level 1 favors speed over ratio; for syrupy's repetitive snapshot-name JSON
    it is typically as small as (or smaller than) the zlib default while much
    faster — see #1156 / #1188.
    """
    return zlib.compress(
        json.dumps(data, separators=(",", ":")).encode(),
        level=1,
    )


def decompress_json(data: bytes) -> Any:
    """Inverse of :func:`compress_json`."""
    return json.loads(zlib.decompress(data))


def should_use_snapshot_file_lock(config: Any) -> bool:
    """
    Whether amber writes should use an exclusive file lock.

    Enabled automatically when pytest-xdist is distributing work (workers or
    a controller with ``numprocesses > 0``). Same-machine workers only; not
    reliable across remote workers / NFS.
    """
    if is_xdist_worker():
        return True
    return xdist_numprocesses(config) is not None


def set_snapshot_file_lock(enabled: bool, *, timeout: float | None = None) -> None:
    """
    Enable or disable amber write locking for this context.

    Prefer :class:`~syrupy.session.SnapshotSession`, which sets this from
    :func:`should_use_snapshot_file_lock`. Direct callers (tests, scripts) may
    set it explicitly or pass ``file_lock=`` into
    :meth:`~syrupy.extensions.amber.serializer.AmberDataSerializer.write_file`.

    ``timeout`` overrides ``--snapshot-file-lock-timeout`` when not ``None``.
    """
    _snapshot_file_lock.set(enabled)
    if timeout is not None:
        _snapshot_file_lock_timeout.set(timeout)


def snapshot_file_lock_enabled() -> bool:
    """Whether amber write locking is active in this context."""
    return _snapshot_file_lock.get()


def snapshot_file_lock_timeout() -> float:
    """Seconds to wait for an exclusive amber write lock."""
    return _snapshot_file_lock_timeout.get()


def snapshot_write_sidecar_paths(filepath: str | Path) -> tuple[Path, Path]:
    """Return ``(lock_path, tmp_path)`` sidecars for a snapshot file write."""
    path = Path(filepath)
    return path.with_name(path.name + ".lock"), Path(f"{path}.tmp")


def is_snapshot_write_sidecar(filepath: str | Path) -> bool:
    """
    True for write sidecars named ``{file.with.ext}.lock`` / ``.tmp``.

    Single-suffix names like ``photo.tmp`` are treated as real snapshot files.
    """
    name = Path(filepath).name
    for suffix in (".lock", ".tmp"):
        if name.endswith(suffix):
            base = name[: -len(suffix)]
            if "." in base:
                return True
    return False


# Single-file atomic writes use uniquely named temps (``NamedTemporaryFile``).
_SINGLE_FILE_WRITE_TMP_GLOB = ".syrupy-*.tmp"
# Typical filesystem limit for one path component (``NAME_MAX``).
MAX_PATH_COMPONENT = 255


def cleanup_snapshot_write_sidecars(*filepaths: str | Path) -> None:
    """
    Remove lock/tmp sidecars for the given snapshot file paths.

    Cleans amber ``{filepath}.lock`` / ``{filepath}.tmp`` sidecars when those
    names fit on the filesystem, and any orphaned single-file ``.syrupy-*.tmp``
    temps in the same directories (e.g. left behind after a hard kill between
    write and replace).

    Max-length single-file snapshot basenames never get amber sidecars — those
    writes use short ``.syrupy-*.tmp`` names instead — so skip
    ``{name}.lock`` / ``{name}.tmp`` when the constructed name would exceed
    ``NAME_MAX`` rather than attempting an impossible unlink.
    """
    parents_cleaned: set[Path] = set()
    for filepath in filepaths:
        lock_path, tmp_path = snapshot_write_sidecar_paths(filepath)
        # Single-file snapshots can already be 255 chars; appending ``.lock`` /
        # ``.tmp`` cannot name a real sidecar, and ``unlink`` would raise
        # ``ENAMETOOLONG``. Those writes never create amber-style sidecars.
        if len(lock_path.name) <= MAX_PATH_COMPONENT:
            lock_path.unlink(missing_ok=True)
        if len(tmp_path.name) <= MAX_PATH_COMPONENT:
            tmp_path.unlink(missing_ok=True)
        parent = Path(filepath).parent
        if parent in parents_cleaned:
            continue
        parents_cleaned.add(parent)
        if not parent.is_dir():
            continue
        for orphan in parent.glob(_SINGLE_FILE_WRITE_TMP_GLOB):
            orphan.unlink(missing_ok=True)


# ~3s total — AV / indexer holds on Windows can outlast a shorter budget.
_WINDOWS_IO_RETRY_DELAYS = (0.01, 0.02, 0.05, 0.1, 0.2, 0.4, 0.5, 0.5, 1.0)


@contextmanager
def open_with_permission_retry(
    path: str | Path,
    mode: str = "r",
    *,
    encoding: str | None = None,
    newline: str | None = None,
) -> Iterator[Any]:
    """
    Open ``path``, retrying Windows ``PermissionError`` sharing violations.

    Snapshot discovery can race an atomic replace from another xdist worker.
    On Windows that briefly denies readers with ``PermissionError``.
    """
    handle: Any = None
    for delay in (*_WINDOWS_IO_RETRY_DELAYS, None):
        try:
            handle = open(  # noqa: SIM115
                path, mode, encoding=encoding, newline=newline
            )
            break
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)
    with handle:
        yield handle


def replace_atomic(src: str | Path, dst: str | Path) -> None:
    """
    Replace ``dst`` with ``src`` (like ``os.replace``), with Windows retries.

    On Windows, ``os.replace`` can raise ``PermissionError`` if another process
    briefly has ``dst`` open; retry before surfacing a clear error.
    """
    src_path, dst_path = Path(src), Path(dst)
    last_error: OSError | None = None
    for delay in _WINDOWS_IO_RETRY_DELAYS:
        try:
            os.replace(src_path, dst_path)
            return
        except PermissionError as exc:
            last_error = exc
            time.sleep(delay)
        except OSError as exc:
            raise OSError(
                f"Failed to atomically replace '{dst_path}' with '{src_path}': {exc}"
            ) from exc
    raise OSError(
        f"Failed to atomically replace '{dst_path}' with '{src_path}' "
        f"after retries: {last_error}"
    ) from last_error


def _lock_timeout_error(path: Path, timeout: float) -> TimeoutError:
    return TimeoutError(
        f"Timed out after {timeout:.0f}s waiting for exclusive lock on '{path}'"
    )


# Windows ERROR_LOCK_VIOLATION — write into an ``msvcrt``-locked region.
_WINERROR_LOCK_VIOLATION = 33


def _is_lock_denied_write(exc: BaseException) -> bool:
    """True when Windows mandatory locking blocked the sentinel write."""
    return getattr(exc, "winerror", None) == _WINERROR_LOCK_VIOLATION


def _lock_region_ready(lock_path: Path) -> bool:
    """
    True once byte 0 is the ``\\0`` sentinel, or a held mandatory lock makes
    that byte unreadable (Windows) — either way ``msvcrt.locking`` can proceed.
    """
    try:
        if lock_path.stat().st_size < 1:
            return False
    except OSError:
        return False
    try:
        with open(lock_path, "rb") as lock_file:
            return lock_file.read(1) == b"\0"
    except OSError:
        # Locked region on Windows — size already confirmed a lockable byte.
        return True


def _initialize_lock_file(lock_path: Path) -> None:
    """
    Write the ``\\0`` lock sentinel if missing or not at byte 0.

    Exclusive-create publishes the path before this write. Callers must not
    lock the file until :func:`_lock_region_ready` — on Windows ``msvcrt``
    locks are mandatory and fail this write with ``PermissionError``
    (``winerror`` ``ERROR_LOCK_VIOLATION``). Reading a held region is treated
    as success (the sentinel already exists).
    """
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
    except FileExistsError:
        try:
            fd = os.open(str(lock_path), os.O_RDWR)
        except FileNotFoundError:
            return
    try:
        if os.fstat(fd).st_size >= 1:
            try:
                first = os.read(fd, 1)
            except PermissionError:
                # Another process holds the mandatory lock on byte 0.
                return
            if first == b"\0":
                return
            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
        # Offset is 0. Do not append: ``a+b`` writes at EOF and leaves byte 0 missing.
        os.write(fd, b"\0")
    finally:
        os.close(fd)


def _ensure_lock_file(
    lock_path: Path, path: Path, *, timeout: float, deadline: float
) -> None:
    """Create the lock file, waiting until its sentinel byte is visible."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    delay = 0.01
    while True:
        if _lock_region_ready(lock_path):
            return
        try:
            _initialize_lock_file(lock_path)
        except PermissionError as exc:
            # Retry only mandatory-lock conflicts; other access errors fail fast.
            if not _is_lock_denied_write(exc):
                raise
        if _lock_region_ready(lock_path):
            return
        if time.monotonic() >= deadline:
            raise _lock_timeout_error(path, timeout)
        time.sleep(delay)
        delay = min(delay * 1.5, 0.1)


def _acquire_exclusive_lock(
    lock_file: Any, path: Path, *, timeout: float, deadline: float
) -> None:
    """Block until an exclusive lock is acquired, or raise after the timeout."""
    delay = 0.01
    if os.name == "nt":
        import msvcrt

        while True:
            acquired = False
            try:
                lock_file.seek(0)
                # An empty file has no region to lock. Locking it anyway denies
                # the initializer's write on Windows.
                if lock_file.read(1) == b"\0":
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
                    acquired = True
            except OSError:
                acquired = False
            if acquired:
                return
            if time.monotonic() >= deadline:
                raise _lock_timeout_error(path, timeout) from None
            time.sleep(delay)
            delay = min(delay * 1.5, 0.1)
    else:
        import fcntl

        while True:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise _lock_timeout_error(path, timeout) from None
                time.sleep(delay)
                delay = min(delay * 1.5, 0.1)


def _release_exclusive_lock(lock_file: Any) -> None:
    if os.name == "nt":
        import msvcrt

        lock_file.seek(0)
        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
    else:
        import fcntl

        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


@contextmanager
def exclusive_file_lock(
    filepath: str | Path, *, timeout: float | None = None
) -> Iterator[None]:
    """
    Cross-process exclusive lock for coordinating snapshot file updates.

    Used so pytest-xdist workers can safely read-modify-write the same amber
    file without silently clobbering each other's merges (see #1237).

    Waits up to ``timeout`` seconds (default:
    :func:`snapshot_file_lock_timeout`, typically 60s from
    ``--snapshot-file-lock-timeout``) on both Unix and Windows, then raises
    ``TimeoutError``.

    Lockfiles are not deleted on release (unsafe with concurrent openers).
    :class:`~syrupy.session.SnapshotSession` removes them after the run when no
    writers remain (and on interrupt during ``finish``).
    """
    path = Path(filepath)
    lock_path, _ = snapshot_write_sidecar_paths(path)
    wait = snapshot_file_lock_timeout() if timeout is None else timeout
    deadline = time.monotonic() + wait
    _ensure_lock_file(lock_path, path, timeout=wait, deadline=deadline)
    with open(lock_path, "r+b") as lock_file:
        _acquire_exclusive_lock(lock_file, path, timeout=wait, deadline=deadline)
        try:
            yield
        finally:
            _release_exclusive_lock(lock_file)


def warn_selected_collected_mismatch(
    selected_nodeids: Sequence[str], collected_nodeids: set[str]
) -> None:
    """Warn when selected tests are missing from collected items (unused detection)."""
    missing = [nodeid for nodeid in selected_nodeids if nodeid not in collected_nodeids]
    if not missing:
        return
    sample = missing[0]
    extra = f" (and {len(missing) - 1} more)" if len(missing) > 1 else ""
    warnings.warn(
        gettext(
            "syrupy: {count} selected test(s) missing from collected items "
            "(e.g. {sample}{extra}); unused snapshot detection may be incomplete"
        ).format(count=len(missing), sample=sample, extra=extra),
        UserWarning,
        stacklevel=2,
    )


def warn_incomplete_worker_reports(*, received: int, expected: int) -> None:
    """Warn when xdist worker syrupy reports are missing (unused detection unsafe)."""
    warnings.warn(
        gettext(
            "syrupy: received {received} of {expected} xdist worker snapshot "
            "reports; unused snapshot detection skipped to avoid false removals"
        ).format(received=received, expected=expected),
        UserWarning,
        stacklevel=2,
    )


def walk_snapshot_dir(
    root: str | Path, *, ignore_extensions: list[str] | None = None
) -> Iterator[str]:
    ignore_exts: set[str] = set(ignore_extensions or [])

    for filepath in Path(root).rglob("*"):
        if not filepath.name.startswith(".") and filepath.is_file():
            # Sidecars from concurrent amber writes (#1237), e.g. ``a.ambr.lock``.
            if is_snapshot_write_sidecar(filepath):
                continue
            if filepath.suffixes and filepath.suffixes[-1][1:] in ignore_exts:
                continue
            yield str(filepath)


def import_module_member(path: str) -> Any:
    sep = "."
    [*module_parts, module_member_name] = path.split(sep)
    module_name = sep.join(module_parts)

    if not module_name:
        raise FailedToLoadModuleMember(
            gettext("Cannot load member '{}' without module path").format(
                module_member_name,
            )
        )
    try:
        module = import_module(module_name)
    except ModuleNotFoundError as e:
        raise FailedToLoadModuleMember(
            gettext("Module '{}' does not exist.").format(module_name)
        ) from e

    try:
        return getattr(module, module_member_name)
    except AttributeError as e:
        raise FailedToLoadModuleMember(
            gettext("Member '{}' not found in module '{}'.").format(
                module_member_name,
                module_name,
            )
        ) from e


def get_env_value(env_var_name: str) -> object:
    try:
        return json.loads(os.environ[env_var_name])
    except (KeyError, TypeError, json.decoder.JSONDecodeError):
        return os.environ.get(env_var_name)


def set_attrs(obj: Any, attrs: dict[str, Any]) -> Any:
    for k in attrs:
        setattr(obj, k, attrs[k])


@contextmanager
def obj_attrs(obj: Any, attrs: dict[str, Any]) -> Iterator[None]:
    prev_attrs = {k: getattr(obj, k, None) for k in attrs}
    try:
        yield set_attrs(obj, attrs)
    finally:
        set_attrs(obj, prev_attrs)


def qdiff(
    lines_a: "Sequence[str]",
    lines_b: "Sequence[str]",
    *,
    line_diff_limit: int = DIFF_LINE_COUNT_LIMIT,
    line_size_limit: int = DIFF_LINE_WIDTH_LIMIT,
) -> "Iterator[str]":
    """
    Wrapper around difflib ndiff to bail early
    https://github.com/python/cpython/issues/65452
    """
    first_diff_line_idx = 0
    first_diff_char_idx = 0

    for i in range(max(len(lines_a), len(lines_b))):
        line_a = "".join(lines_a[i : i + 1])
        line_b = "".join(lines_b[i : i + 1])
        if line_a != line_b:
            first_diff_line_idx = i
            for j in range(max(len(line_a), len(line_b))):
                char_a = line_a[j : j + 1]
                char_b = line_b[j : j + 1]
                if char_a != char_b:
                    first_diff_char_idx = j
                    break
            break

    def adjust_lines(lines: "Sequence[str]") -> "Sequence[str]":
        line_idx_from = max(first_diff_line_idx - line_diff_limit, 0)
        line_idx_to = first_diff_line_idx + line_diff_limit

        symbol_hidden_line = SYMBOL_ELLIPSIS + SYMBOL_ELLIPSIS
        return (
            # include an indicator in the diff if this was not the first line
            ([symbol_hidden_line] if line_idx_from > 0 else [])
            # show included lines with the ends truncated off
            + [
                adj_line
                for n, line in enumerate(
                    lines[line_idx_from:line_idx_to], start=line_idx_from
                )
                # window the first differing line around the first different char
                for line_start, line_end in [
                    (
                        (
                            max(first_diff_char_idx - line_size_limit, 0)
                            if n == first_diff_line_idx
                            else 0
                        ),
                        (
                            first_diff_char_idx + line_size_limit
                            if n == first_diff_line_idx
                            else line_size_limit
                        ),
                    ),
                ]
                for adj_line in [
                    (SYMBOL_ELLIPSIS if line_start > 0 else "")
                    + line[line_start:line_end]
                    + (SYMBOL_ELLIPSIS if line_end < len(line) else "")
                ]
            ]
            # include an indicator in the diff if this was not the last line
            + ([symbol_hidden_line] if line_idx_to < len(lines) else [])
        )

    return ndiff(adjust_lines(lines_a), adjust_lines(lines_b))
