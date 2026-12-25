import datetime
import random

import pytest

from syrupy.extensions.json import JSONSnapshotExtension
from syrupy.matchers import path_type, round_floats


@pytest.fixture
def snapshot_json(snapshot):
    return snapshot.use_extension(JSONSnapshotExtension)


def test_matcher(snapshot_json):
    content = {
        "int": random.randint(1, 100),
        "date": datetime.datetime.now(datetime.UTC),
        "foo": {
            "x": "y",
            "another_date": datetime.datetime.now(datetime.UTC),
        },
    }
    matcher = path_type(
        {
            "int": (int,),
            "date": (datetime.date,),
            "foo.another_date": (dict, datetime.datetime),
        }
    )
    assert snapshot_json(matcher=matcher) == content


def test_round_floats_matcher(snapshot_json):
    assert snapshot_json(matcher=round_floats(ndigits=3)) == {
        "value": 1.23456789,
        "nested": [2.0 / 3.0, 0.1 + 0.2],
    }
