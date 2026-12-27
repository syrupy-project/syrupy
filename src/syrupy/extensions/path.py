import difflib
import os
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path, PurePath, PurePosixPath
from stat import S_ISDIR, S_ISLNK, S_ISREG
from typing import (
    TYPE_CHECKING,
    Any,
    Literal,
    cast,
)

from syrupy.constants import TEXT_ENCODING
from syrupy.extensions.amber.serializer import AmberDataSerializer
from syrupy.extensions.single_file import (
    SingleFileSnapshotExtension,
    WriteMode,
)
from syrupy.terminal import _is_color_disabled, reset

if TYPE_CHECKING:
    from collections.abc import Iterator

    from syrupy.types import (
        PropertyFilter,
        PropertyMatcher,
        PropertyPath,
        SerializableData,
        SerializedData,
    )


class PathSnapshotError(ValueError):
    """Raised when a path cannot be snapshotted deterministically."""


@dataclass(frozen=True)
class _PathEntry:
    relative_path: str
    kind: Literal["file", "directory", "symlink"]
    content: str = ""
    target: str = ""


class PathSnapshotExtension(SingleFileSnapshotExtension):
    """Snapshot file or directory contents as deterministic text.

    A file is serialized as its UTF-8 text content with normalized ``\\n``
    line endings. A directory is serialized as a manifest of its entries sorted
    by relative POSIX path; file entries include their content, and symlinks
    inside the directory are recorded without being followed. If the root path
    itself is a symlink, it is followed like a normal filesystem path.

    ``include`` / ``exclude`` filters apply to directory entries and ``matcher``
    applies to file contents using the usual syrupy property path semantics.
    Matchers receive file content as ``data`` and are responsible for returning
    the replacement text.

    Diffs are rendered as unified diffs. When ``pygments`` is installed and
    terminal colors are enabled, diff output is syntax highlighted using the
    same ``DiffLexer`` / ``TerminalFormatter`` pattern as pytest; otherwise a
    plain unified diff is returned.
    """

    _write_mode = WriteMode.TEXT
    file_extension = "path"

    def serialize(
        self,
        data: "SerializableData",
        *,
        exclude: "PropertyFilter | None" = None,
        include: "PropertyFilter | None" = None,
        matcher: "PropertyMatcher | None" = None,
    ) -> "SerializedData":
        if not isinstance(data, Path):
            if isinstance(data, PurePath):
                raise TypeError(
                    "PathSnapshotExtension requires a concrete pathlib.Path to "
                    f"read contents, got {type(data).__name__}"
                )
            raise TypeError(
                "PathSnapshotExtension expects a pathlib.Path, "
                f"got {type(data).__name__}"
            )

        display_path = self._root_display_path(data)
        try:
            mode = data.stat().st_mode
        except FileNotFoundError:
            raise PathSnapshotError(
                f"Path does not exist or is not a file or directory: '{display_path}'"
            ) from None
        except OSError as exc:
            raise PathSnapshotError(
                f"Unable to inspect path '{display_path}': {exc.strerror or exc}"
            ) from exc

        if S_ISDIR(mode):
            return self._serialize_directory(
                data,
                exclude=exclude,
                include=include,
                matcher=matcher,
            )
        if S_ISREG(mode):
            content = self._read_text(data, display_path=display_path)
            content = self._apply_matcher(
                content,
                matcher=matcher,
                path=((data.name, str),),
            )
            return content

        raise PathSnapshotError(f"Unsupported special file: '{display_path}'")

    def diff_lines(
        self,
        serialized_data: "SerializedData",
        snapshot_data: "SerializedData",
    ) -> "Iterator[str]":
        expected = str(snapshot_data).splitlines()
        received = str(serialized_data).splitlines()
        unified = list(
            difflib.unified_diff(
                expected,
                received,
                fromfile="snapshot",
                tofile="received",
                lineterm="\n",
                n=self._context_line_count,
            )
        )
        plain_lines = [line.rstrip("\n") for line in unified]
        if _is_color_disabled() or not plain_lines:
            yield from plain_lines
            return

        highlighted = self._highlight_lines(plain_lines)
        if highlighted is None:
            yield from plain_lines
            return
        yield from highlighted

    @staticmethod
    def _highlight_lines(lines: list[str]) -> list[str] | None:
        source = "\n".join(lines)
        if not source:
            return None
        try:
            pygments: Any = import_module("pygments")
            terminal_formatter: Any = import_module("pygments.formatters.terminal")
            diff_lexer: Any = import_module("pygments.lexers.diff")
            formatter = terminal_formatter.TerminalFormatter(
                bg=os.getenv("PYTEST_THEME_MODE", "dark"),
                style=os.getenv("PYTEST_THEME"),
            )
            lexer = diff_lexer.DiffLexer()
            highlighted = cast(
                str,
                pygments.highlight(source, lexer, formatter),
            )
        except Exception:
            return None

        if highlighted.endswith("\n") and not source.endswith("\n"):
            highlighted = highlighted[:-1]
        highlighted_lines = highlighted.splitlines()
        if len(highlighted_lines) != len(lines):
            return None
        return [reset(line) for line in highlighted_lines]

    def _serialize_directory(
        self,
        root: Path,
        *,
        exclude: "PropertyFilter | None",
        include: "PropertyFilter | None",
        matcher: "PropertyMatcher | None",
    ) -> str:
        entries = list(
            self._walk_directory(
                root,
                current=root,
                relative_parts=(),
                path=(),
                exclude=exclude,
                include=include,
                matcher=matcher,
            )
        )
        entries.sort(key=lambda entry: entry.relative_path)
        return self._format_directory(entries)

    def _walk_directory(
        self,
        root: Path,
        *,
        current: Path,
        relative_parts: tuple[str, ...],
        path: "PropertyPath",
        exclude: "PropertyFilter | None",
        include: "PropertyFilter | None",
        matcher: "PropertyMatcher | None",
    ) -> "Iterator[_PathEntry]":
        try:
            children = sorted(current.iterdir(), key=lambda child: child.name)
        except OSError as exc:
            display_path = (
                PurePosixPath(*relative_parts).as_posix()
                if relative_parts
                else self._root_display_path(root)
            )
            raise PathSnapshotError(
                f"Unable to list directory '{display_path}': {exc.strerror or exc}"
            ) from exc

        for child in children:
            name = child.name
            if self._is_filtered_out(
                name,
                path=path,
                exclude=exclude,
                include=include,
            ):
                continue

            child_parts = (*relative_parts, name)
            relative_path = PurePosixPath(*child_parts).as_posix()

            try:
                mode = child.lstat().st_mode
            except FileNotFoundError:
                raise PathSnapshotError(
                    f"Path does not exist: '{relative_path}'"
                ) from None
            except OSError as exc:
                raise PathSnapshotError(
                    f"Unable to inspect path '{relative_path}': {exc.strerror or exc}"
                ) from exc
            if S_ISLNK(mode):
                yield _PathEntry(
                    relative_path=relative_path,
                    kind="symlink",
                    target=self._read_symlink(
                        child,
                        root=root,
                        display_path=relative_path,
                    ),
                )
                continue

            if S_ISDIR(mode):
                try:
                    is_empty = next(child.iterdir(), None) is None
                except OSError as exc:
                    raise PathSnapshotError(
                        f"Unable to list directory '{relative_path}': "
                        f"{exc.strerror or exc}"
                    ) from exc
                if is_empty:
                    yield _PathEntry(
                        relative_path=f"{relative_path}/",
                        kind="directory",
                    )
                    continue
                child_path: PropertyPath = (*path, (name, type(child)))
                yield from self._walk_directory(
                    root,
                    current=child,
                    relative_parts=child_parts,
                    path=child_path,
                    exclude=exclude,
                    include=include,
                    matcher=matcher,
                )
            elif S_ISREG(mode):
                content = self._read_text(child, display_path=relative_path)
                entry_path: PropertyPath = (*path, (name, str))
                content = self._apply_matcher(
                    content,
                    matcher=matcher,
                    path=entry_path,
                )
                yield _PathEntry(
                    relative_path=relative_path,
                    kind="file",
                    content=content,
                )
            else:
                raise PathSnapshotError(f"Unsupported special file: '{relative_path}'")

    @staticmethod
    def _format_directory(entries: list[_PathEntry]) -> str:
        blocks: list[str] = []
        for entry in entries:
            if entry.kind == "file":
                blocks.append(f"=== {entry.relative_path} ===\n{entry.content}")
            elif entry.kind == "symlink":
                blocks.append(f"=== {entry.relative_path} -> {entry.target} ===")
            else:
                blocks.append(f"=== {entry.relative_path} ===")
        return "\n".join(blocks)

    @staticmethod
    def _is_filtered_out(
        prop: str,
        *,
        path: "PropertyPath",
        exclude: "PropertyFilter | None",
        include: "PropertyFilter | None",
    ) -> bool:
        if exclude and exclude(prop=prop, path=path):
            return True
        return bool(include and not include(prop=prop, path=path))

    @classmethod
    def _apply_matcher(
        cls,
        content: str,
        *,
        matcher: "PropertyMatcher | None",
        path: "PropertyPath",
    ) -> str:
        if matcher is None:
            return content
        matched = matcher(data=content, path=path)
        if isinstance(matched, str):
            return cls._normalize_newlines(matched)
        if isinstance(matched, PurePath):
            return cls._normalize_newlines(matched.as_posix())
        return cls._normalize_newlines(AmberDataSerializer.serialize(matched))

    @classmethod
    def _read_text(cls, path: Path, *, display_path: str) -> str:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise PathSnapshotError(
                f"Unable to read '{display_path}': {exc.strerror or exc}"
            ) from exc
        if b"\x00" in raw:
            raise PathSnapshotError(f"Cannot snapshot binary file '{display_path}'")
        try:
            text = raw.decode(TEXT_ENCODING)
        except UnicodeDecodeError as exc:
            raise PathSnapshotError(
                f"Cannot snapshot binary or non-UTF-8 file '{display_path}'"
            ) from exc
        return cls._normalize_newlines(text)

    @staticmethod
    def _read_symlink(path: Path, *, root: Path, display_path: str) -> str:
        try:
            target = os.readlink(path)
        except OSError as exc:
            raise PathSnapshotError(
                f"Unable to read symlink '{display_path}': {exc.strerror or exc}"
            ) from exc
        target_path = Path(target)
        if not target_path.is_absolute():
            return PurePath(target).as_posix()

        try:
            resolved_target = target_path.resolve(strict=False)
            resolved_root = root.resolve(strict=False)
        except OSError as exc:
            raise PathSnapshotError(
                f"Unable to resolve symlink '{display_path}': {exc.strerror or exc}"
            ) from exc
        if not resolved_target.is_relative_to(resolved_root):
            raise PathSnapshotError(
                "Cannot snapshot absolute symlink target outside the snapshotted "
                f"directory: '{display_path}'"
            )
        try:
            relative_target = os.path.relpath(resolved_target, start=path.parent)
        except ValueError as exc:
            raise PathSnapshotError(
                f"Unable to resolve symlink '{display_path}': {exc}"
            ) from exc
        return Path(relative_target).as_posix()

    @staticmethod
    def _normalize_newlines(text: str) -> str:
        return text.replace("\r\n", "\n").replace("\r", "\n")

    @staticmethod
    def _root_display_path(path: Path) -> str:
        return path.name or str(path)
