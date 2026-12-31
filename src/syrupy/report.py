import importlib
from collections import defaultdict
from collections.abc import Callable, Generator, Iterator
from dataclasses import (
    dataclass,
    field,
)
from functools import cache, cached_property
from gettext import (
    gettext,
    ngettext,
)
from itertools import chain
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
)

import pytest
from _pytest.mark.expression import Expression as PytestExpression
from _pytest.skipping import xfailed_key

from .constants import PYTEST_NODE_SEP
from .data import (
    Snapshot,
    SnapshotCollection,
    SnapshotCollections,
    SnapshotUnknownCollection,
)
from .exceptions import FailedToLoadModuleMember
from .extensions import DEFAULT_EXTENSION
from .location import PyTestLocation
from .terminal import (
    bold,
    error_style,
    green,
    success_style,
    warning_style,
)
from .utils import import_module_member

if TYPE_CHECKING:
    import argparse

    from .assertion import SnapshotAssertion
    from .extensions.base import AbstractSyrupyExtension
    from .session import ItemStatus


@dataclass
class SnapshotReport:
    """
    This class is responsible for determining the test summary and post execution
    results. It will provide the lines of the report to be printed as well as the
    information used for removal of unused or orphaned snapshots and collections.
    """

    # Initial arguments to the report
    base_dir: Path
    collected_items: set["pytest.Item"]
    selected_items: dict[str, "ItemStatus"]
    options: "argparse.Namespace"
    assertions: list["SnapshotAssertion"]
    # True when --lf removed tests during collection. See SnapshotSession._lf_filtered.
    lf_filtered: bool = False
    # True when pytest-xdist worker syrupy reports are incomplete; unused
    # accounting from a partial merge must not be printed or acted on.
    unused_detection_incomplete: bool = False
    # The test modules pytest collected (whether or not they yielded any test item).
    collected_modules: set[str] = field(default_factory=set)

    # All of these are derived from the initial arguments and via walking the filesystem
    discovered: "SnapshotCollections" = field(default_factory=SnapshotCollections)
    created: "SnapshotCollections" = field(default_factory=SnapshotCollections)
    failed: "SnapshotCollections" = field(default_factory=SnapshotCollections)
    matched: "SnapshotCollections" = field(default_factory=SnapshotCollections)
    updated: "SnapshotCollections" = field(default_factory=SnapshotCollections)
    used: "SnapshotCollections" = field(default_factory=SnapshotCollections)
    _provided_test_paths: dict[str, list[str]] = field(default_factory=dict)
    _keyword_expressions: set["Expression"] = field(default_factory=set)
    _num_xfails: int = field(default=0)
    _extensions: dict[str, "AbstractSyrupyExtension"] = field(default_factory=dict)

    @property
    def update_snapshots(self) -> bool:
        return bool(self.options.update_snapshots)

    @property
    def warn_unused_snapshots(self) -> bool:
        return bool(self.options.warn_unused_snapshots)

    @property
    def disable_unused_snapshots(self) -> bool:
        return bool(
            getattr(self.options, "disable_unused_snapshots", False)
            or self.unused_detection_incomplete
        )

    @property
    def should_delete_unused_snapshots(self) -> bool:
        # Unused snapshots are only removed while updating, unless the user
        # opted out of cleanup with --snapshot-no-cleanup or disabled unused
        # detection entirely.
        return (
            self.update_snapshots
            and not bool(self.options.no_cleanup)
            and not self.disable_unused_snapshots
        )

    @property
    def include_snapshot_details(self) -> bool:
        return bool(self.options.include_snapshot_details)

    @cached_property
    def _collected_items_by_nodeid(self) -> dict[str, "pytest.Item"]:
        return {item.nodeid: item for item in self.collected_items}

    def _invalidate_selection_caches(self) -> None:
        """
        Clear cached properties derived from collected/selected items and snapshot
        collections.

        pytest-xdist merges worker reports into the controller report after
        construction, mutating those inputs; callers must invalidate before reuse.
        """
        for name in (
            "_collected_items_by_nodeid",
            "_ran_locations",
            "_skipped_locations",
            "unused",
            "num_unused",
        ):
            self.__dict__.pop(name, None)

    def _has_xfail(self, item: "pytest.Item") -> bool:
        # xfailed_key is 'private'. I'm open to a better way to do this:
        if xfailed_key in item.stash:
            result = item.stash[xfailed_key]
            if result:
                return result.run
        return False

    def __post_init__(self) -> None:
        self.__parse_invocation_args()

        # We only need to discover snapshots once per test site directory, not
        # once per assertion. Discovery exists to find unused snapshots; skip
        # it when unused detection is off.
        extensions: dict[type[AbstractSyrupyExtension], AbstractSyrupyExtension] = {}
        dirs_discovered: defaultdict[str, set[Any]] = defaultdict(set)
        for assertion in self.assertions:
            extension = assertion.extension
            extension_class = extension.__class__
            extensions.setdefault(extension_class, extension)
            if not self.disable_unused_snapshots:
                discovery_dir = extension.discovery_dirname(
                    test_location=assertion.test_location
                )
                if extension_class not in dirs_discovered[discovery_dir]:
                    dirs_discovered[discovery_dir].add(extension_class)
                    self.discovered.merge(
                        extension.discover_snapshots(
                            test_location=assertion.test_location,
                            ignore_extensions=assertion.session.ignore_file_extensions,
                        )
                    )

            for result in assertion.executions.values():
                snapshot_collection = SnapshotCollection(
                    location=result.snapshot_location
                )
                snapshot_collection.add(
                    Snapshot(name=result.snapshot_name, data=result.final_data)
                )
                self.used.update(snapshot_collection)

                if result.created:
                    self.created.update(snapshot_collection)
                elif result.updated:
                    self.updated.update(snapshot_collection)
                elif result.success:
                    self.matched.update(snapshot_collection)
                else:
                    has_xfail = self._has_xfail(item=result.test_location.item)
                    if has_xfail:
                        self._num_xfails += 1
                    self.failed.update(snapshot_collection)

        if self.disable_unused_snapshots:
            return

        if not extensions and self.collected_items:
            extension_path = getattr(self.options, "default_extension", None)
            try:
                extension_class = (
                    import_module_member(extension_path)
                    if extension_path
                    else DEFAULT_EXTENSION
                )
            except FailedToLoadModuleMember:
                return
            extensions[extension_class] = extension_class()

        # Asserting tests only reveal the snapshot sites of files that used the
        # fixture. Scan the site of every collected test file as well, so that
        # collections orphaned by deleted test files or tests that dropped the
        # fixture are still discovered (see #1250).
        for item in {item.path: item for item in self.collected_items}.values():
            location = PyTestLocation(item)
            for extension in extensions.values():
                extension_class = extension.__class__
                discovery_dir = extension.discovery_dirname(test_location=location)
                if extension_class in dirs_discovered[discovery_dir]:
                    continue
                dirs_discovered[discovery_dir].add(extension_class)
                collections = extension.discover_snapshots(
                    test_location=location,
                    ignore_extensions=self.options.ignore_file_extensions,
                )
                self.discovered.merge(collections)
                self._extensions.update(
                    {
                        collection.location: extension
                        for collection in collections
                        if collection.has_snapshots
                    }
                )

    def __parse_invocation_args(self) -> None:
        """
        Parse the invocation arguments to extract some information for test selection
        This compiles and saves values from `-k`, `--pyargs` and test dir path

        https://docs.pytest.org/en/stable/reference.html#command-line-flags
        https://docs.pytest.org/en/stable/reference.html#config

        Summary
        -k: is evaluated and used to match against snapshot names when present
        -m/--deselect: not parsed here; collected tests that were not selected
        keep their snapshots, the same way skipped tests do
        --pyargs: arguments are imported to get their file locations
        [args]: a path provided e.g. tests/test_file.py::TestClass::test_method
        would result in `"tests/test_file.py"` being stored as the location in a
        dictionary with `["TestClass", "test_method"]` being the test node path
        """

        if self.options.keyword:
            self._keyword_expressions.add(Expression.compose(self.options.keyword))
        for file_or_dir in self.options.file_or_dir:
            parts = file_or_dir.split(PYTEST_NODE_SEP)
            package_or_filepath = parts[0].strip()
            filepath = Path(package_or_filepath)
            if self.options.pyargs:
                try:
                    mod = importlib.import_module(package_or_filepath)
                    if mod.__file__ is not None:
                        filepath = Path(mod.__file__)
                except pytest.skip.Exception:
                    pass
                except Exception:
                    pass
            filepath_abs = str(
                filepath if filepath.is_absolute() else filepath.absolute()
            )
            self._provided_test_paths[filepath_abs] = parts[1:]

    @property
    def num_created(self) -> int:
        return self._count_snapshots(self.created)

    @cached_property
    def num_failed(self) -> int:
        return self._count_snapshots(self.failed)

    @property
    def num_matched(self) -> int:
        return self._count_snapshots(self.matched)

    @property
    def num_updated(self) -> int:
        return self._count_snapshots(self.updated)

    @cached_property
    def num_unused(self) -> int:
        return self._count_snapshots(self.unused)

    @property
    def selected_all_collected_items(self) -> bool:
        # --lf with no cached failures reruns the whole suite, so the option
        # alone must not suppress unused-snapshot removal.
        if self.lf_filtered:
            return False
        return self._collected_items_by_nodeid.keys() == self.selected_items.keys()

    @property
    def skipped_items(self) -> Iterator["pytest.Item"]:
        by_id = self._collected_items_by_nodeid
        return (
            by_id[nodeid]
            for nodeid in self.selected_items
            if self.selected_items[nodeid].value == "skipped" and nodeid in by_id
        )

    @property
    def deselected_items(self) -> Iterator["pytest.Item"]:
        return (
            item
            for nodeid, item in self._collected_items_by_nodeid.items()
            if nodeid not in self.selected_items
        )

    @property
    def ran_items(self) -> Iterator["pytest.Item"]:
        by_id = self._collected_items_by_nodeid
        return (
            by_id[nodeid]
            for nodeid in self.selected_items
            if self.selected_items[nodeid] and nodeid in by_id
        )

    @cached_property
    def unused(self) -> "SnapshotCollections":
        """
        Iterate over each snapshot that was discovered but never used and compute
        if the snapshot was unused because the test attached to it was never run,
        or if the snapshot is obsolete and therefore is a candidate for removal.

        Summary, if a snapshot was supposed to be run based on the invocation args
        and it was not, then it should be marked as unused otherwise ignored.
        Snapshots of skipped or deselected tests are ignored: those tests did not
        run, so the snapshot cannot be judged obsolete.
        """
        unused_collections = SnapshotCollections()
        for unused_snapshot_collection in self._diff_snapshot_collections(
            self.discovered, self.used
        ):
            snapshot_location = unused_snapshot_collection.location
            if (
                self._provided_test_paths
                and not self._ran_items_match_location(snapshot_location)
                and not self._directory_selection_allows_cleanup(snapshot_location)
            ):
                # Paths/Packages were provided to pytest and the snapshot location does
                # not match any of ran tests therefore ignore this unused snapshot file
                continue

            if not self._provided_test_paths and self._owning_module_not_collected(
                snapshot_location
            ):
                # No path was provided, so pytest collected from `testpaths` or the
                # invocation directory. A test module that exists on disk but was kept
                # out of collection (`--ignore`, `pytest_ignore_collect`) still owns
                # these snapshots: they are not unused.
                continue

            provided_nodes = self._get_matching_path_nodes(snapshot_location)
            if self.selected_all_collected_items and not any(provided_nodes):
                # All collected tests were run and files were not filtered by ::node
                # therefore the snapshot collection file at this location can be deleted
                unused_snapshots = {
                    snapshot
                    for snapshot in unused_snapshot_collection
                    if not self._skipped_items_match_name(
                        snapshot_location=snapshot_location, snapshot_name=snapshot.name
                    )
                }
                mark_for_removal = (
                    snapshot_location not in self.used
                    and not unused_snapshot_collection.has_snapshots
                    and not self._skipped_items_match_name(
                        snapshot_location=snapshot_location,
                        snapshot_name=Path(snapshot_location).stem,
                    )
                )
            else:
                unused_snapshots = {
                    snapshot
                    for snapshot in unused_snapshot_collection
                    if self._selected_items_match_name(
                        snapshot_location=snapshot_location, snapshot_name=snapshot.name
                    )
                    and self._provided_nodes_match_name(
                        snapshot_location=snapshot_location,
                        snapshot_name=snapshot.name,
                        provided_nodes=provided_nodes,
                    )
                    and not self._skipped_items_match_name(
                        snapshot_location=snapshot_location, snapshot_name=snapshot.name
                    )
                }
                mark_for_removal = False

            if unused_snapshots:
                marked_unused_snapshot_collection = SnapshotCollection(
                    location=snapshot_location
                )
                for snapshot in unused_snapshots:
                    marked_unused_snapshot_collection.add(snapshot)
                unused_collections.add(marked_unused_snapshot_collection)
            elif mark_for_removal:
                unused_collections.add(
                    SnapshotUnknownCollection(location=snapshot_location)
                )
        return unused_collections

    @property
    def lines(self) -> Iterator[str]:
        """
        These are the lines printed at the end of a test run. Example:
        ```
        2 snapshots passed. 5 snapshots generated. 1 unused snapshot deleted.

        Re-run pytest with --snapshot-update to delete unused snapshots.
        ```
        """
        if self.disable_unused_snapshots:
            yield warning_style(
                gettext(
                    "Unused snapshot detection is disabled "
                    "(--snapshot-disable-unused). This is not recommended."
                )
            )

        summary_lines: list[str] = []
        if self.num_failed and self._num_xfails < self.num_failed:
            summary_lines.append(
                ngettext(
                    "{} snapshot failed.",
                    "{} snapshots failed.",
                    self.num_failed - self._num_xfails,
                ).format(error_style(self.num_failed - self._num_xfails)),
            )
            if self._num_xfails:
                summary_lines.append(
                    ngettext(
                        "{} snapshot xfailed.",
                        "{} snapshots xfailed.",
                        self._num_xfails,
                    ).format(warning_style(self._num_xfails)),
                )
        if self.num_matched:
            summary_lines.append(
                ngettext(
                    "{} snapshot passed.",
                    "{} snapshots passed.",
                    self.num_matched,
                ).format(success_style(self.num_matched))
            )
        if self.num_created:
            summary_lines.append(
                ngettext(
                    "{} snapshot generated.",
                    "{} snapshots generated.",
                    self.num_created,
                ).format(green(self.num_created))
            )
        if self.num_updated:
            summary_lines.append(
                ngettext(
                    "{} snapshot updated.",
                    "{} snapshots updated.",
                    self.num_updated,
                ).format(green(self.num_updated))
            )
        if not self.disable_unused_snapshots and self.num_unused:
            if self.should_delete_unused_snapshots:
                text_singular = "{} unused snapshot deleted."
                text_plural = "{} unused snapshots deleted."
            else:
                text_singular = "{} snapshot unused."
                text_plural = "{} snapshots unused."
            if self.update_snapshots or self.warn_unused_snapshots:
                text_count = warning_style(self.num_unused)
            else:
                text_count = error_style(self.num_unused)
            summary_lines.append(
                ngettext(text_singular, text_plural, self.num_unused).format(text_count)
            )
        yield " ".join(summary_lines)

        if not self.disable_unused_snapshots and self.num_unused:
            yield ""
            if self.update_snapshots or self.include_snapshot_details:
                base_message = (
                    "Deleted" if self.should_delete_unused_snapshots else "Unused"
                )
                for snapshots, path_to_file in self.__iterate_snapshot_collection(
                    self.unused
                ):
                    unused_snapshots = ", ".join(map(bold, sorted(snapshots)))
                    yield (
                        warning_style(gettext(base_message))
                        + f" {unused_snapshots} ({path_to_file})"
                    )
            if not self.update_snapshots:
                message = gettext(
                    "Re-run pytest with --snapshot-update to delete unused snapshots."
                )
                if self.warn_unused_snapshots:
                    yield warning_style(message)
                else:
                    yield error_style(message)

        if self.num_created and self.update_snapshots and self.include_snapshot_details:
            yield ""
            for snapshots, path_to_file in self.__iterate_snapshot_collection(
                self.created
            ):
                created_snapshots = ", ".join(map(bold, sorted(snapshots)))
                yield (
                    warning_style(gettext("Generated"))
                    + f" {created_snapshots} ({path_to_file})"
                )

        if self.num_updated and self.update_snapshots and self.include_snapshot_details:
            yield ""
            for snapshots, path_to_file in self.__iterate_snapshot_collection(
                self.updated
            ):
                updated_snapshots = ", ".join(map(bold, sorted(snapshots)))
                yield (
                    warning_style(gettext("Updated"))
                    + f" {updated_snapshots} ({path_to_file})"
                )

    def __iterate_snapshot_collection(
        self, collection: "SnapshotCollections"
    ) -> Generator[tuple[Generator[str, None, None], str], Any, None]:
        for snapshot_collection in collection:
            filepath = snapshot_collection.location
            snapshots = (snapshot.name for snapshot in snapshot_collection)

            try:
                path_to_file = str(Path(filepath).relative_to(self.base_dir))
            except ValueError:
                # this is just used for display, so better to fallback to
                # something vaguely reasonable (the full path) than give up
                path_to_file = filepath

            yield (snapshots, path_to_file)

    def _diff_snapshot_collections(
        self,
        snapshot_collections1: "SnapshotCollections",
        snapshot_collections2: "SnapshotCollections",
    ) -> "SnapshotCollections":
        """
        Find the difference between two collections of snapshot collections. While
        preserving the location site to all collections in the first collections.
        That is a collection with collection sites {A{1,2}, B{3,4}, C{5,6}} with
        snapshot collections when diffed with another collection with snapshots
        {A{1,2}, B{3,4}, D{7,8}}  will result in a collection with the contents
        {A{}, B{}, C{5,6}}.
        """
        diffed_snapshot_collections = SnapshotCollections()
        for snapshot_collection1 in snapshot_collections1:
            snapshot_collection2 = snapshot_collections2.get(
                snapshot_collection1.location
            ) or SnapshotCollection(location=snapshot_collection1.location)
            diffed_snapshot_collection = SnapshotCollection(
                location=snapshot_collection1.location
            )
            for snapshot in snapshot_collection1:
                if not snapshot_collection2.get(snapshot.name):
                    diffed_snapshot_collection.add(snapshot)
            diffed_snapshot_collections.add(diffed_snapshot_collection)
        return diffed_snapshot_collections

    def _count_snapshots(self, snapshot_collections: "SnapshotCollections") -> int:
        """
        Count all the snapshots at all the locations in the snapshot collections
        """
        return sum(
            len(snapshot_collection) for snapshot_collection in snapshot_collections
        )

    def _is_matching_path(self, snapshot_location: str, provided_path: str) -> bool:
        """
        Check if a snapshot location matches the path provided by checking that the
        provided path folder is in a parent position relative to the snapshot location
        """
        path = Path(provided_path)
        return str(path if path.is_dir() else path.parent) in snapshot_location

    def _get_matching_path_nodes(self, snapshot_location: str) -> list[list[str]]:
        """
        For the snapshot location provided, get the nodes of the test paths provided to
        pytest on invocation. If there were no paths provided then this list should be
        empty. If there are paths without nodes provided then this is a list of empties
        """
        return [
            self._provided_test_paths[path]
            for path in self._provided_test_paths
            if self._is_matching_path(snapshot_location, path)
        ]

    def _provided_nodes_match_name(
        self,
        snapshot_location: str,
        snapshot_name: str,
        provided_nodes: list[list[str]],
    ) -> bool:
        """
        Check that a snapshot name matches the node paths provided.
        If no nodes are filtered, provided_nodes is empty, which means
        all nodes should be matched.
        """
        if not provided_nodes:
            return True
        for node_path in provided_nodes:
            if snapshot_name in ".".join(node_path):
                return True
        return False

    def _provided_keywords_match_name(self, snapshot_name: str) -> bool:
        """
        Check that a snapshot name would have been included by the keyword
        expression parsed from the invocation arguments
        """
        names = snapshot_name.split(".")
        return any(
            expr.evaluate(lambda subname: any(subname in name for name in names))
            for expr in self._keyword_expressions
        )

    @staticmethod
    def _index_by_basename(
        items: Iterator["pytest.Item"],
    ) -> dict[str, list["PyTestLocation"]]:
        """
        Group test locations by the basename of the file they live in.

        A snapshot can only be claimed by a test whose file basename is either the
        snapshot's own stem or the name of its parent directory (see
        ``PyTestLocation._matches_snapshot_basename``).
        """
        index: defaultdict[str, list[PyTestLocation]] = defaultdict(list)
        for item in items:
            location = PyTestLocation(item)
            index[location.basename].append(location)
        return index

    @cached_property
    def _ran_locations(self) -> dict[str, list["PyTestLocation"]]:
        return self._index_by_basename(self.ran_items)

    @cached_property
    def _skipped_locations(self) -> dict[str, list["PyTestLocation"]]:
        # Deselected tests (`-k`, `-m`, `--deselect`) did not run either.
        return self._index_by_basename(chain(self.skipped_items, self.deselected_items))

    @staticmethod
    def _candidates(
        index: dict[str, list["PyTestLocation"]], snapshot_location: str
    ) -> list["PyTestLocation"]:
        """The only test locations that could possibly claim this snapshot."""
        path = Path(snapshot_location)
        candidates = [*index.get(path.stem, ())]
        if path.parent.name != path.stem:
            candidates += index.get(path.parent.name, ())
        return candidates

    def _ran_items_match_name(self, snapshot_location: str, snapshot_name: str) -> bool:
        """
        Check that a snapshot name would match a test node using the Pytest location
        """
        for location in self._candidates(self._ran_locations, snapshot_location):
            if self._matches_location(
                location, snapshot_location
            ) and location.matches_snapshot_name(snapshot_name):
                return True
        return False

    def _skipped_items_match_name(
        self, snapshot_location: str, snapshot_name: str
    ) -> bool:
        """
        Check that a snapshot name belongs to a test skipped or deselected this session
        This being true means that it will not be deleted even if the it is unused
        """
        for location in self._candidates(self._skipped_locations, snapshot_location):
            if self._matches_location(
                location, snapshot_location
            ) and location.matches_snapshot_name(snapshot_name):
                return True
        return False

    def _selected_items_match_name(
        self, snapshot_location: str, snapshot_name: str
    ) -> bool:
        """
        Check that a snapshot name should be treated as selected by the current session
        This being true means that if the snapshot was not used then it will be deleted
        """
        if self._keyword_expressions:
            return self._provided_keywords_match_name(snapshot_name)
        return self._ran_items_match_name(
            snapshot_location=snapshot_location, snapshot_name=snapshot_name
        )

    def _ran_items_match_location(self, snapshot_location: str) -> bool:
        """
        Check if any test run in the current session should match the snapshot location
        This being true means that if no snapshot in the collection was used then it
        should be discarded as obsolete
        """
        return any(
            self._matches_location(location, snapshot_location)
            for location in self._candidates(self._ran_locations, snapshot_location)
        )

    def _matches_location(
        self, location: "PyTestLocation", snapshot_location: str
    ) -> bool:
        """
        Associate a snapshot path with a test.

        Prefer the extension that discovered the file. Single-file snapshots
        truncate long parametrized names, and only that extension knows the
        resulting filename.
        """
        extension = self._extensions.get(snapshot_location)
        if extension is None:
            return location.matches_snapshot_location(snapshot_location)
        return extension.matches_test_location(
            test_location=location, snapshot_location=snapshot_location
        )

    def _owning_module_not_collected(self, snapshot_location: str) -> bool:
        """
        True when the test module that owns this snapshot collection exists on disk
        but was not collected. A module that was collected and yields no test (its
        tests were removed) is not this case: its snapshots are unused.
        """
        modules = PyTestLocation.owning_test_modules(snapshot_location)
        return bool(modules) and not any(
            PyTestLocation.module_path_key(module) in self.collected_modules
            for module in modules
        )

    def _directory_selection_allows_cleanup(self, snapshot_location: str) -> bool:
        """
        True when a directory path argument covers this snapshot and the owning
        test module is gone.

        Directory args (e.g. ``pytest . --snapshot-update``) must still clean
        orphans left by deleted test files. They must not delete snapshots for
        tests excluded from collection with ``--ignore`` / similar, where the
        module still exists on disk.
        """
        if not any(
            Path(path).is_dir() and Path(snapshot_location).is_relative_to(path)
            for path in self._provided_test_paths
        ):
            return False
        return not PyTestLocation.owning_test_module_exists(snapshot_location)


@cache
def _compile_keyword_expression(keyword: str) -> "PytestExpression":
    return PytestExpression.compile(keyword)


@dataclass(frozen=True)
class Expression:
    """
    Evaluate a pytest ``-k`` keyword expression against snapshot names.

    Delegates parsing and evaluation to pytest's own expression implementation
    so that the ``and``/``or``/``not``/parenthesis operators behave exactly like
    ``-k`` selection. A previous hand rolled version ignored those operators and
    only did substring matching, which wrongly marked deselected snapshots (for
    example ``-k 'not foo'``) as unused.
    """

    keyword: str = ""

    def evaluate(self, matcher: Callable[[str], bool]) -> bool:
        # pytest's matcher protocol allows extra keyword arguments (for mark
        # expressions); keyword matching only ever passes the positional name.
        return _compile_keyword_expression(self.keyword).evaluate(matcher)  # type: ignore[arg-type]

    @staticmethod
    def compose(value: str) -> "Expression":
        return Expression(keyword=value)
