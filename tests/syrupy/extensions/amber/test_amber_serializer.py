from collections import (
    OrderedDict,
    namedtuple,
)
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

import pytest

from syrupy.data import Snapshot, SnapshotCollection
from syrupy.exceptions import TaintedSnapshotError
from syrupy.extensions.amber import AmberSnapshotExtension
from syrupy.extensions.amber.serializer import (
    AmberDataSerializer,
    MalformedAmberFile,
)
from syrupy.filters import props
from syrupy.matchers import path_type


def test_non_snapshots(snapshot):
    with pytest.raises(AssertionError):
        assert "Lorem ipsum." == "Muspi merol."


def test_reflection(snapshot):
    """assert [expected|snapshot] == [actual|received]"""
    assert snapshot(name="reflectionA") == snapshot
    assert snapshot == snapshot
    assert snapshot == snapshot(name="reflectionA")


def test_empty_snapshot(snapshot):
    assert snapshot == None
    assert snapshot == ""


def test_snapshot_markers(snapshot):
    """
    Test snapshot markers do not break serialization when in snapshot data
    """
    marker_strings = (
        AmberDataSerializer._marker_prefix,
        f"{AmberDataSerializer._indent}{AmberDataSerializer._marker_prefix}",
        f"{AmberDataSerializer._marker_prefix}{AmberDataSerializer.Marker.Divider}",
        f"{AmberDataSerializer._marker_prefix}{AmberDataSerializer.Marker.Name}:",
    )
    assert snapshot == "\n".join(marker_strings)


def test_newline_control_characters(snapshot):
    assert snapshot == "line 1\nline 2"
    assert snapshot == "line 1\r\nline 2"
    assert snapshot == "line 1\r\nline 2\r\n"
    assert snapshot == "line 1\rline 2\r"
    assert snapshot == "line 1\rline 2\n"
    assert snapshot == "line 1\rline 2"


def test_multiline_string_in_dict(snapshot):
    lines = "line 1\nline 2"
    assert {"value": lines} == snapshot


def test_deeply_nested_multiline_string_in_dict(snapshot):
    lines = "line 1\nline 2\nline 3"
    d = {"value_a": {"value_b": lines}}
    assert d == snapshot


@pytest.mark.parametrize("actual", [False, True])
def test_bool(actual, snapshot):
    assert actual == snapshot


@pytest.mark.parametrize(
    "actual",
    [
        "",
        r"Raw string",
        r"Escaped \n",
        r"Backslash \u U",
        "🥞🐍🍯",
        "singleline:",
        "- singleline",
        "multi-line\nline 2\nline 3",
        "multi-line\nline 2\n  line 3",
        "string with 'quotes'",
        b"Byte string",
    ],
    ids=lambda x: "",
)
def test_string(snapshot, actual):
    assert snapshot == actual


def test_multiple_snapshots(snapshot):
    assert "First." == snapshot
    snapshot.assert_match("Second.")
    assert snapshot == "Third."


ExampleTuple = namedtuple("ExampleTuple", ["a", "b", "c", "d"])


def test_tuple(snapshot):
    assert snapshot == ("this", "is", ("a", "tuple"))
    assert snapshot == ExampleTuple(a="this", b="is", c="a", d={"named", "tuple"})
    assert snapshot == ()


@pytest.mark.parametrize(
    "actual",
    [
        {"this", "is", "a", "set"},
        {"contains", "frozen", frozenset({"1", "2"})},
        {"contains", "tuple", (1, 2)},
        {"contains", "namedtuple", ExampleTuple(a=1, b=2, c=3, d=4)},
        set(),
    ],
)
def test_set(snapshot, actual):
    assert snapshot == actual


@dataclass
class DataclassPoint:
    x: int
    y: int


@dataclass
class DataclassWithStrSet:
    my_str_set: set[str]


def test_dataclass(snapshot):
    assert DataclassPoint(x=1, y=2) == snapshot


def test_dataclass_nested_str_set(snapshot):
    """Nested sets inside dataclasses must serialize with sorted members (#1048)."""
    assert DataclassWithStrSet({"1", " 2", "3", "4", "5", "6", "7"}) == snapshot


def test_sort_partial_order_is_deterministic():
    # frozensets order by the subset relation, which is only a partial order:
    # these three are pairwise incomparable (neither is a subset of another),
    # so a plain sorted() leaves them in input order. sort() must normalize to
    # a stable order regardless of input order, otherwise a set/dict of
    # frozensets serializes differently across runs (hash-seeded iteration).
    a = frozenset({"a", "b"})
    b = frozenset({"a", "c"})
    c = frozenset({"a", "d"})
    assert list(AmberDataSerializer.sort([a, b, c])) == list(
        AmberDataSerializer.sort([c, b, a])
    )


@pytest.mark.parametrize(
    "actual",
    [
        {"b": True, "c": "Some text.", "d": ["1", 2], "a": {"e": False}},
        {"b": True, "c": "Some ttext.", "d": ["1", 2], "a": {"e": False}},
        {
            1: True,
            "a": "Some ttext.",
            "multi\nline\nkey": "Some morre text.",
            frozenset({"1", "2"}): ["1", 2],
            ExampleTuple(a=1, b=2, c=3, d=4): {"e": False},
        },
        {},
        {"key": ["line1\nline2"]},
        {"key": [1, "line1\nline2", 2, "line3\nline4"]},
        {"key": [1, ["line1\nline2"], 2]},
    ],
)
def test_dict(snapshot, actual):
    assert actual == snapshot


def test_numbers(snapshot):
    assert snapshot == 3.5
    assert snapshot == 7
    assert snapshot == 2 / 6


@pytest.mark.parametrize(
    "actual",
    [
        [],
        ["this", "is", "a", "list"],
        ["contains", "empty", []],
        [1, 2, "string", {"key": "value"}],
    ],
)
def test_list(snapshot, actual):
    assert actual == snapshot


def test_generator_serialization():
    assert AmberDataSerializer.serialize(x for x in range(3)) == (
        "generator(\n  0,\n  1,\n  2,\n)"
    )
    assert AmberDataSerializer.serialize(x for x in []) == "generator(\n)"
    assert AmberDataSerializer.serialize([(x for x in range(2))]) == (
        "list([\n  generator(\n    0,\n    1,\n  ),\n])"
    )


def test_iterator_serialization():
    # map, filter, zip, enumerate and plain iterators are Iterator, like
    # generators, so their entries have to be materialized before they are read.
    doubled = map(lambda x: x * 2, range(3))  # noqa: C417 - a map object is the subject
    assert AmberDataSerializer.serialize(doubled) == "map(\n  0,\n  2,\n  4,\n)"
    assert AmberDataSerializer.serialize(filter(None, [0, 1, 2])) == (
        "filter(\n  1,\n  2,\n)"
    )
    assert AmberDataSerializer.serialize(zip([1, 2], [3, 4], strict=True)) == (
        "zip(\n  tuple(\n    1,\n    3,\n  ),\n  tuple(\n    2,\n    4,\n  ),\n)"
    )
    assert AmberDataSerializer.serialize(enumerate(["a"])) == (
        "enumerate(\n  tuple(\n    0,\n    'a',\n  ),\n)"
    )
    assert AmberDataSerializer.serialize(iter([1, 2])) == (
        "list_iterator(\n  1,\n  2,\n)"
    )
    inner = map(lambda x: x, range(2))  # noqa: C417 - a map object is the subject
    assert (
        AmberDataSerializer.serialize([inner])
        == "list([\n  map(\n    0,\n    1,\n  ),\n])"
    )


list_cycle = [1, 2, 3]
list_cycle.append(list_cycle)

dict_cycle = {"a": 1, "b": 2, "c": 3}
dict_cycle.update(d=dict_cycle)


@pytest.mark.parametrize("cyclic", [list_cycle, dict_cycle])
def test_cycle(cyclic, snapshot):
    assert cyclic == snapshot


class CustomClass:
    a = 1
    b = "2"
    c = list_cycle
    d = dict_cycle
    _protected_variable = None
    __private_variable = None

    def __init__(self, x=None):
        self.x = x
        self._y = 1
        self.__z = 2

    def public_method(self, a, b=1, *, c, d=None):
        pass

    def _protected_method(self):
        pass

    def __private_method(self):
        pass


def test_custom_object_repr(snapshot):
    assert CustomClass(CustomClass()) == snapshot


class TestClass:
    def test_class_method_name(self, snapshot):
        assert snapshot == "this is in a test class"

    @pytest.mark.parametrize("actual", ["a", "b", "c"])
    def test_class_method_parametrized(self, snapshot, actual):
        assert snapshot == actual

    @pytest.mark.parametrize("actual", ["x", "y", "z"])
    class TestNestedClass:
        def test_nested_class_method(self, snapshot, actual):
            assert snapshot == f"parameterized nested class method {actual}"


class TestSubClass(TestClass):
    pass


@pytest.mark.parametrize("parameter_with_dot", ("value.with.dot",))
def test_parameter_with_dot(parameter_with_dot, snapshot):
    assert parameter_with_dot == snapshot


@pytest.mark.parametrize("parameter_1", ("foo",))
@pytest.mark.parametrize("parameter_2", ("bar",))
def test_doubly_parametrized(parameter_1, parameter_2, snapshot):
    assert parameter_1 == snapshot
    assert parameter_2 == snapshot


def test_ordered_dict(snapshot):
    d = OrderedDict()
    d["b"] = 0
    d["a"] = 1
    assert snapshot == d


def test_many_sorted(snapshot):
    for i in range(25):
        assert i == snapshot


def function_to_test(
    var1, var2="test_val", var3: str = "test_val2", *, kwvar1, kwvar2="some_val"
) -> str:
    return "2"


def test_function_in_file(snapshot):
    assert snapshot == function_to_test


def test_function_local(snapshot):
    def local_function_to_test(
        var1, var2="test_val", var3: str = "test_val2", *, kwvar1, kwvar2="some_val"
    ) -> int:
        return 1

    assert snapshot == local_function_to_test


def _write_collection(path: Path, snapshots: dict[str, str], **kwargs) -> None:
    collection = SnapshotCollection(location=str(path))
    for name, data in snapshots.items():
        collection.add(Snapshot(name=name, data=data))
    AmberDataSerializer.write_file(collection, merge=False, file_lock=False, **kwargs)


def test_write_preserves_trailing_newline_in_snapshot_data(tmp_path: Path) -> None:
    path = tmp_path / "trailing.ambr"
    _write_collection(path, {"test_trailing": "'line'\n"})

    recalled = AmberDataSerializer.read_file(str(path)).get("test_trailing")
    assert recalled is not None
    assert recalled.data == "'line'\n"
    assert "  'line'\n  \n# ---\n" in path.read_text(encoding="utf-8")


def test_snapshot_sort_key_uses_collection_order_and_strips_numeric_suffix() -> None:
    alpha = Snapshot(name="test_alpha")
    alpha_again = Snapshot(name="test_alpha.1")
    dotted = Snapshot(name="test_alpha.beta")
    orphan = Snapshot(name="test_orphan")
    name_order = {"test_alpha": 0, "test_zebra": 1}

    assert AmberDataSerializer.snapshot_sort_key(alpha, name_order) == (0, "test_alpha")
    assert AmberDataSerializer.snapshot_sort_key(alpha_again, name_order) == (
        0,
        "test_alpha.1",
    )
    assert AmberDataSerializer.snapshot_sort_key(dotted, name_order) == (
        2,
        "test_alpha.beta",
    )
    assert AmberDataSerializer.snapshot_sort_key(orphan, name_order) == (
        2,
        "test_orphan",
    )


def test_write_orders_snapshots_by_collection_index(tmp_path: Path) -> None:
    path = tmp_path / "ordered.ambr"
    _write_collection(
        path,
        {
            "test_zebra": "'z'",
            "test_alpha.1": "'a1'",
            "test_alpha": "'a'",
            "test_orphan": "'o'",
        },
        name_order={"test_alpha": 0, "test_zebra": 1},
    )

    written = path.read_text(encoding="utf-8")
    assert written.index("# name: test_alpha\n") < written.index(
        "# name: test_alpha.1\n"
    )
    assert written.index("# name: test_alpha.1\n") < written.index(
        "# name: test_zebra\n"
    )
    assert written.index("# name: test_zebra\n") < written.index(
        "# name: test_orphan\n"
    )


def test_wrong_serializer_version_taints_snapshots(tmp_path: Path) -> None:
    path = tmp_path / "old.ambr"
    path.write_text(
        "# serializer version: 0\n# name: test_old\n  'value'\n# ---\n",
        encoding="utf-8",
    )

    collection = AmberDataSerializer.read_file(str(path))
    snapshot = collection.get("test_old")
    assert collection.tainted
    assert snapshot is not None
    assert snapshot.tainted
    assert snapshot.data == "'value'"

    with pytest.raises(TaintedSnapshotError) as exc_info:
        AmberSnapshotExtension().read_snapshot_data_from_location(
            snapshot_location=str(path),
            snapshot_name="test_old",
            session_id="tainted-session",
        )
    assert exc_info.value.snapshot_data == "'value'"


def test_missing_serializer_version_taints_collection(tmp_path: Path) -> None:
    path = tmp_path / "missing-version.ambr"
    path.write_text("# name: test_old\n  'value'\n# ---\n", encoding="utf-8")

    collection = AmberDataSerializer.read_file(str(path))
    snapshot = collection.get("test_old")
    assert collection.tainted
    assert snapshot is not None
    assert snapshot.data == "'value'"


def test_missing_snapshot_name_is_malformed(tmp_path: Path) -> None:
    path = tmp_path / "missing-name.ambr"
    path.write_text(
        "# serializer version: 1\n# name:\n  'value'\n# ---\n",
        encoding="utf-8",
    )

    with pytest.raises(MalformedAmberFile, match="Missing snapshot name"):
        AmberDataSerializer.read_file(str(path))


def test_version_marker_after_snapshot_is_malformed(tmp_path: Path) -> None:
    path = tmp_path / "late-version.ambr"
    path.write_text(
        "# name: test_old\n  'value'\n# serializer version: 1\n# ---\n",
        encoding="utf-8",
    )

    with pytest.raises(MalformedAmberFile, match="Version must be specified"):
        AmberDataSerializer.read_file(str(path))


@pytest.mark.parametrize(
    "actual",
    [
        Path("/tmp/foo/bar"),
        PurePosixPath("relative/posix/path"),
        PureWindowsPath(r"C:\Users\syrupy"),
        {"nested": Path("/var/log/app.log"), "sibling": PurePosixPath("a/b")},
    ],
    ids=["path", "pure_posix", "pure_windows", "nested"],
)
def test_pathlib_paths(snapshot, actual):
    """Path/PurePath serialize with a stable Path(...) posix form (#829)."""
    assert actual == snapshot


def test_pathlib_paths_with_matcher_and_filter():
    data = {"keep": PurePosixPath("a/b"), "drop": PurePosixPath("c/d")}
    serialized = AmberDataSerializer.serialize(
        data,
        exclude=props("drop"),
        matcher=path_type(
            types=(PurePath,), replacer=lambda path, _: path.as_posix().upper()
        ),
    )
    assert "keep" in serialized
    assert "'A/B'" in serialized
    assert "drop" not in serialized
    assert "C/D" not in serialized
