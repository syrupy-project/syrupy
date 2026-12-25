"""Example: Approximate snapshot comparison

Override ``matches`` to keep a full-precision snapshot and accept later values
that are close within a tolerance. The stored snapshot keeps the original
baseline values.

JSON snapshots are used here so the comparator can parse both sides and walk
nested values. The same ``matches`` override works for other extensions once
the serialized data can be compared structurally.
"""

import json
import math

import pytest

from syrupy.extensions.json import JSONSnapshotExtension


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _approx_equal(
    received: object,
    expected: object,
    *,
    rel_tol: float,
    abs_tol: float,
) -> bool:
    if _is_number(received) and _is_number(expected):
        return math.isclose(
            float(received),
            float(expected),
            rel_tol=rel_tol,
            abs_tol=abs_tol,
        )
    if isinstance(received, dict) and isinstance(expected, dict):
        return received.keys() == expected.keys() and all(
            _approx_equal(
                received[key],
                expected[key],
                rel_tol=rel_tol,
                abs_tol=abs_tol,
            )
            for key in received
        )
    if isinstance(received, list) and isinstance(expected, list):
        return len(received) == len(expected) and all(
            _approx_equal(left, right, rel_tol=rel_tol, abs_tol=abs_tol)
            for left, right in zip(received, expected, strict=True)
        )
    return received == expected


class ApproxJSONSnapshotExtension(JSONSnapshotExtension):
    rel_tol = 1e-6
    abs_tol = 1e-12

    def matches(self, *, serialized_data, snapshot_data):
        try:
            received = json.loads(serialized_data)
            expected = json.loads(snapshot_data)
        except (TypeError, json.JSONDecodeError):
            return serialized_data == snapshot_data
        return _approx_equal(
            received,
            expected,
            rel_tol=self.rel_tol,
            abs_tol=self.abs_tol,
        )


@pytest.fixture
def snapshot_approx(snapshot):
    return snapshot.use_extension(ApproxJSONSnapshotExtension)


def test_approx_nested_floats(snapshot_approx):
    # Snapshot stores a nearby baseline; these values pass within rel/abs.
    assert {
        "label": "measurement",
        "pi": 3.141592653589793,
        "values": [0.1 + 0.2, 1.0000001],
    } == snapshot_approx
