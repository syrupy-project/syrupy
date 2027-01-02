import json
from collections import (
    OrderedDict,
    namedtuple,
)
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import pytest

from syrupy.extensions.amber.serializer import AmberDataSerializer
from syrupy.extensions.json import JSONSnapshotExtension


@pytest.fixture
def snapshot_json(snapshot):
    return snapshot.use_extension(JSONSnapshotExtension)


def test_non_snapshots(snapshot_json):
    with pytest.raises(AssertionError):
        assert "Lorem ipsum." == "Muspi merol."


def test_reflection(snapshot_json):
    assert snapshot_json == snapshot_json


def test_empty_snapshot(snapshot_json):
    assert snapshot_json == None
    assert snapshot_json == ""


def test_snapshot_markers(snapshot_json):
    """
    Test snapshot markers do not break serialization when in snapshot data
    """
    marker_strings = (
        AmberDataSerializer._marker_prefix,
        f"{AmberDataSerializer._indent}{AmberDataSerializer._marker_prefix}",
        f"{AmberDataSerializer._marker_prefix}{AmberDataSerializer.Marker.Divider}",
        f"{AmberDataSerializer._marker_prefix}{AmberDataSerializer.Marker.Name}:",
    )
    assert snapshot_json == "\n".join(marker_strings)


def test_newline_control_characters(snapshot_json):
    assert snapshot_json == "line 1\nline 2"
    assert snapshot_json == "line 1\r\nline 2"
    assert snapshot_json == "line 1\r\nline 2\r\n"
    assert snapshot_json == "line 1\rline 2\r"
    assert snapshot_json == "line 1\rline 2\n"
    assert snapshot_json == "line 1\rline 2"


def test_multiline_string_in_dict(snapshot_json):
    lines = "line 1\nline 2"
    assert {"value": lines} == snapshot_json


def test_deeply_nested_multiline_string_in_dict(snapshot_json):
    lines = "line 1\nline 2\nline 3"
    d = {"value_a": {"value_b": lines}}
    assert d == snapshot_json


@pytest.mark.parametrize("actual", [False, True])
def test_bool(actual, snapshot_json):
    assert actual == snapshot_json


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
def test_string(snapshot_json, actual):
    assert snapshot_json == actual


def test_multiple_snapshots(snapshot_json):
    assert "First." == snapshot_json
    snapshot_json.assert_match("Second.")
    assert snapshot_json == "Third."


ExampleTuple = namedtuple("ExampleTuple", ["a", "b", "c", "d"])


def test_tuple(snapshot_json):
    assert snapshot_json == ("this", "is", ("a", "tuple"))
    assert snapshot_json == ExampleTuple(a="this", b="is", c="a", d={"named", "tuple"})
    assert snapshot_json == ()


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
def test_set(snapshot_json, actual):
    assert snapshot_json == actual


def test_sort_partial_order_is_deterministic():
    # frozensets order by the subset relation, which is only a partial order:
    # these three are pairwise incomparable (neither is a subset of another),
    # so a plain sorted() leaves them in input order. sort() must normalize to
    # a stable order regardless of input order, otherwise a set of frozensets
    # serializes differently across runs (hash-seeded iteration).
    a = frozenset({"a", "b"})
    b = frozenset({"a", "c"})
    c = frozenset({"a", "d"})
    assert list(JSONSnapshotExtension.sort([a, b, c])) == list(
        JSONSnapshotExtension.sort([c, b, a])
    )


def test_sort_mixed_types_with_equal_str_is_deterministic():
    # 1 and "1" tie under the previous key=str fallback, leaving their order
    # to hash-seeded set iteration.
    assert list(JSONSnapshotExtension.sort([1, "1", 2, "2"])) == ["1", 1, "2", 2]
    assert list(JSONSnapshotExtension.sort(["2", 2, "1", 1])) == ["1", 1, "2", 2]


def test_sort_does_not_consume_iterators():
    iterator = iter([1, 2])
    assert list(JSONSnapshotExtension.sort([iterator, "a"])) == [iterator, "a"]
    assert list(iterator) == [1, 2]


def test_sort_homogeneous_scalars_keep_natural_order():
    assert list(JSONSnapshotExtension.sort([2, 10, 1])) == [1, 2, 10]
    assert list(JSONSnapshotExtension.sort(["b", "a", "c"])) == ["a", "b", "c"]
    assert list(JSONSnapshotExtension.sort([2.5, 1.0, 1.5])) == [1.0, 1.5, 2.5]
    assert list(JSONSnapshotExtension.sort([True, False])) == [False, True]
    assert list(JSONSnapshotExtension.sort([])) == []


def test_serialize_partial_order_frozensets_have_stable_order():
    ext = JSONSnapshotExtension()
    value = {
        frozenset({"alpha"}),
        frozenset({"beta"}),
        frozenset({"gamma"}),
        frozenset({"delta"}),
    }
    assert json.loads(ext.serialize(value)) == [
        ["alpha"],
        ["beta"],
        ["delta"],
        ["gamma"],
    ]


def test_serialize_mixed_subset_frozensets_have_stable_order():
    ext = JSONSnapshotExtension()
    value = {
        frozenset({"a"}),
        frozenset({"a", "b"}),
        frozenset({"c"}),
        frozenset({"c", "d"}),
        frozenset({"e"}),
    }
    # Keep the deterministic pre-sort order. Applying sorted() here is
    # version-dependent because subset comparison is only a partial order.
    assert json.loads(ext.serialize(value)) == [
        ["a", "b"],
        ["a"],
        ["c", "d"],
        ["c"],
        ["e"],
    ]
    items = list(value)
    assert list(JSONSnapshotExtension.sort(items)) == list(
        JSONSnapshotExtension.sort(items[::-1])
    )


def test_serialize_mixed_int_str_set_order():
    ext = JSONSnapshotExtension()
    assert json.loads(ext.serialize({1, "1", 2, "2"})) == ["1", 1, "2", 2]
    assert json.loads(ext.serialize({None, "None"})) == ["None", None]
    assert json.loads(ext.serialize({True, "True"})) == ["True", True]
    assert json.loads(ext.serialize({1.5, "1.5"})) == ["1.5", 1.5]


def test_serialize_nested_frozenset_tuple_set_order():
    ext = JSONSnapshotExtension()
    value = {(frozenset({"b", "a"}), 1), (frozenset({"c"}), 2)}
    assert json.loads(ext.serialize(value)) == [[["a", "b"], 1], [["c"], 2]]


def test_serialize_homogeneous_sets_and_dict_keys_keep_natural_order():
    ext = JSONSnapshotExtension()
    assert json.loads(ext.serialize({2, 10, 1})) == [1, 2, 10]
    assert json.loads(ext.serialize({"b", "a", "c"})) == ["a", "b", "c"]
    assert json.loads(ext.serialize({"b": 1, "a": 2, "c": 3})) == {
        "a": 2,
        "b": 1,
        "c": 3,
    }
    assert list(json.loads(ext.serialize({"b": 1, "a": 2, "c": 3}))) == ["a", "b", "c"]
    assert json.loads(ext.serialize(ExampleTuple(a=1, b=2, c=3, d=4))) == {
        "a": 1,
        "b": 2,
        "c": 3,
        "d": 4,
    }


def test_serialize_fast_path_and_partial_order_in_same_payload():
    ext = JSONSnapshotExtension()
    value = {
        "items": {2, 10, 1},
        "groups": {frozenset({"b"}), frozenset({"a"})},
        "mixed": {1, "1"},
    }
    assert json.loads(ext.serialize(value)) == {
        "groups": [["a"], ["b"]],
        "items": [1, 2, 10],
        "mixed": ["1", 1],
    }


def test_serialize_mixed_set_sorts_iterators_without_consuming_them_first():
    ext = JSONSnapshotExtension()
    iterator = iter([1, 2])
    assert list(JSONSnapshotExtension.sort([iterator, "a"])) == [iterator, "a"]
    assert list(iterator) == [1, 2]

    iterator = iter([1, 2])
    assert json.loads(ext.serialize({iterator, "a"})) == [[1, 2], "a"]


def test_sort_covers_remaining_container_and_object_forms():
    def fn(a, b=1):
        return a

    class Default:
        pass

    class DefaultStr:
        def __str__(self):
            return "default-str"

    class WithStr:
        def __str__(self):
            return "custom-str"

        def __repr__(self):
            return "WithStr()"

    class WithRepr:
        def __repr__(self):
            return "WithRepr()"

    singleton = (1,)
    nested = (frozenset({"b", "a"}),)
    cyclic: list[Any] = []
    cyclic.append(cyclic)
    default = Default()
    default_str = DefaultStr()
    with_repr = WithRepr()
    with_str = WithStr()

    assert list(JSONSnapshotExtension.sort([singleton, "x"])) == [singleton, "x"]
    assert list(JSONSnapshotExtension.sort([nested, "x"])) == [nested, "x"]
    assert list(JSONSnapshotExtension.sort([fn, "a"])) == [fn, "a"]
    assert list(JSONSnapshotExtension.sort([with_repr, "a"])) == [with_repr, "a"]
    assert list(JSONSnapshotExtension.sort([with_str, "a"])) == ["a", with_str]
    assert list(JSONSnapshotExtension.sort([default, "a"])) == [default, "a"]
    assert list(JSONSnapshotExtension.sort([default_str, "a"])) == ["a", default_str]
    assert list(JSONSnapshotExtension.sort([(1,), (1, 2), (2,)])) == [
        (1,),
        (1, 2),
        (2,),
    ]
    assert list(JSONSnapshotExtension.sort([{"b": 1, "a": 2}, [2, 1], "x"])) == [
        [2, 1],
        "x",
        {"b": 1, "a": 2},
    ]
    assert list(JSONSnapshotExtension.sort([{2, 1}, "x"])) == ["x", {1, 2}]
    assert list(JSONSnapshotExtension.sort([cyclic, "a"])) == [cyclic, "a"]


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
            "key": None,
        },
        {},
        {"key": ["line1\nline2"]},
        {"key": [1, "line1\nline2", 2, "line3\nline4"]},
        {"key": [1, ["line1\nline2"], 2]},
    ],
)
def test_dict(snapshot_json, actual):
    assert actual == snapshot_json


def test_numbers(snapshot_json):
    assert snapshot_json == 3.5
    assert snapshot_json == 7
    assert snapshot_json == 2 / 6


@pytest.mark.parametrize(
    "actual",
    [
        [],
        ["this", "is", "a", "list"],
        ["contains", "empty", []],
        [1, 2, "string", {"key": "value"}],
    ],
)
def test_list(snapshot_json, actual):
    assert actual == snapshot_json


list_cycle = [1, 2, 3]
list_cycle.append(list_cycle)

dict_cycle = {"a": 1, "b": 2, "c": 3}
dict_cycle.update(d=dict_cycle)


@pytest.mark.parametrize("cyclic", [list_cycle, dict_cycle])
def test_cycle(cyclic, snapshot_json):
    assert cyclic == snapshot_json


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


def test_custom_object_repr(snapshot_json):
    assert CustomClass(CustomClass()) == snapshot_json


class TestClass:
    def test_class_method_name(self, snapshot_json):
        assert snapshot_json == "this is in a test class"

    @pytest.mark.parametrize("actual", ["a", "b", "c"])
    def test_class_method_parametrized(self, snapshot_json, actual):
        assert snapshot_json == actual

    @pytest.mark.parametrize("actual", ["x", "y", "z"])
    class TestNestedClass:
        def test_nested_class_method(self, snapshot_json, actual):
            assert snapshot_json == f"parameterized nested class method {actual}"


class TestSubClass(TestClass):
    pass


@pytest.mark.parametrize("parameter_with_dot", ("value.with.dot",))
def test_parameter_with_dot(parameter_with_dot, snapshot_json):
    assert parameter_with_dot == snapshot_json


@pytest.mark.parametrize("parameter_1", ("foo",))
@pytest.mark.parametrize("parameter_2", ("bar",))
def test_doubly_parametrized(parameter_1, parameter_2, snapshot_json):
    assert parameter_1 == snapshot_json
    assert parameter_2 == snapshot_json


def test_ordered_dict(snapshot_json):
    d = OrderedDict()
    d["b"] = 0
    d["a"] = OrderedDict(b=True, a=False)
    assert snapshot_json == d


def function_to_test(
    var1, var2="test_val", var3: str = "test_val2", *, kwvar1, kwvar2="some_val"
) -> str:
    return "2"


def test_function_in_file(snapshot_json):
    assert snapshot_json == function_to_test


def test_function_local(snapshot_json):
    def local_function_to_test(
        var1, var2="test_val", var3: str = "test_val2", *, kwvar1, kwvar2="some_val"
    ) -> int:
        return 1

    assert snapshot_json == local_function_to_test


def test_iterator_serialization():
    ext = JSONSnapshotExtension()
    doubled = map(lambda x: x * 2, range(3))  # noqa: C417 - a map object is the subject
    assert json.loads(ext.serialize(doubled)) == [0, 2, 4]
    assert json.loads(ext.serialize(filter(None, [0, 1, 2]))) == [1, 2]
    assert json.loads(ext.serialize(zip([1, 2], [3, 4], strict=True))) == [
        [1, 3],
        [2, 4],
    ]
    assert json.loads(ext.serialize(enumerate("ab"))) == [[0, "a"], [1, "b"]]
    assert json.loads(ext.serialize(iter([1, 2]))) == [1, 2]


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
def test_pathlib_paths(snapshot_json, actual):
    """Path/PurePath serialize as posix strings for cross-platform snapshots (#829)."""
    assert actual == snapshot_json


def test_serialize_non_string_dict_keys_are_stringified() -> None:
    extension = JSONSnapshotExtension()
    assert extension.serialize({1: "value"}) == '{\n  "1": "value"\n}\n'
    assert extension.serialize({"a": {2: "nested"}}) == (
        '{\n  "a": {\n    "2": "nested"\n  }\n}\n'
    )
    assert json.loads(
        extension.serialize({True: "t", None: "n", 1.5: "f"})
    ) == {"true": "t", "null": "n", "1.5": "f"}


def test_serialize_duplicate_keys_after_stringifying_raise() -> None:
    extension = JSONSnapshotExtension()
    with pytest.raises(ValueError, match="Duplicate JSON object key '1'"):
        extension.serialize({1: "A", "1": "B"})
