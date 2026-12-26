import datetime
from collections import namedtuple
from types import MappingProxyType

import pytest

from syrupy.extensions.json import JSONSnapshotExtension
from syrupy.filters import (
    paths,
    paths_include,
    props,
)


@pytest.fixture
def snapshot_json(snapshot):
    return snapshot.use_extension(JSONSnapshotExtension)


@pytest.mark.parametrize(
    "content",
    [
        {},
        ["an array"],
        {
            "str": "foo",
            "int": -1,
            "float": 4.2,
            "array": [1, 2, 3],
            "null": None,
            "datetime": datetime.datetime(2021, 1, 31, 23, 59),
            "date": datetime.date(2021, 1, 31),
        },
    ],
)
def test_serializer(snapshot_json, content):
    assert snapshot_json == content


def test_exclude_simple(snapshot_json):
    content = {
        "id": 123456789,
        "foo": "__SHOULD_BE_REMOVED_FROM_JSON__",
        "I'm": "still alive",
        "nested": {
            "foo": "is still alive",
        },
    }
    assert snapshot_json(exclude=props("id", "foo")) == content
    assert snapshot_json(exclude=paths("id", "foo")) == content


def test_include_simple(snapshot_json):
    content = {
        "id": 123456789,
        "foo": "__SHOULD_BE_REMOVED_FROM_JSON__",
        "I'm": "still alive",
        "nested": {
            "foo": "is still alive",
        },
    }
    assert snapshot_json(include=props("id", "foo")) == content
    assert snapshot_json(include=paths("id", "foo")) == content


def test_exclude_nested(snapshot_json):
    content = {
        "a": "b",
        "foo": {
            "bar": "__SHOULD_BE_REMOVED_FROM_JSON__",
        },
        "x": {
            "y": {
                "z": "__SHOULD_BE_REMOVED_FROM_JSON__",
                "zz": "I'm still there",
            }
        },
    }
    assert snapshot_json(exclude=paths("foo.bar", "x.y.z")) == content


def test_exclude_in_json_with_empty_values(snapshot_json):
    content = {
        "foo": "bar",
        "none": None,
        "empty_dict": {},
        "empty_list": [],
    }
    assert snapshot_json(exclude=props("foo")) == content


def test_exclude_namedtuple_field(snapshot_json):
    Event = namedtuple("Event", "name created_at")
    content = Event("signup", "__SHOULD_BE_REMOVED_FROM_JSON__")
    assert snapshot_json(exclude=paths("created_at")) == content


def test_exclude_mappingproxy_key(snapshot_json):
    content = {
        "config": MappingProxyType(
            {"b": 1, "a": 2, "token": "__SHOULD_BE_REMOVED_FROM_JSON__"}
        )
    }
    assert snapshot_json(exclude=paths("config.token")) == content


def test_mappingproxy_serializes_like_dict():
    content = {"b": [1.5, None], "a": {"nested": True}}
    extension = JSONSnapshotExtension()
    assert extension.serialize(MappingProxyType(content)) == extension.serialize(
        content
    )


def test_exclude_list_item(snapshot_json):
    content = {"rows": ["header", "__SHOULD_BE_REMOVED_FROM_JSON__"]}
    assert snapshot_json(exclude=paths("rows.1")) == content


def test_include_list_item(snapshot_json):
    content = {"a": [{"v": 2}, {"v": "__SHOULD_BE_REMOVED_FROM_JSON__"}]}
    assert snapshot_json(include=paths_include(["a", "0", "v"])) == content
