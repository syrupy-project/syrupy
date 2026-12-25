from pathlib import Path

import pytest

from syrupy.data import Snapshot, SnapshotCollection
from syrupy.extensions.amber import (
    AmberDataSerializerSorted,
    AmberSnapshotExtension,
)


class AmberSortedSnapshotExtension(AmberSnapshotExtension):
    serializer_class = AmberDataSerializerSorted


@pytest.fixture
def snapshot(snapshot):
    return snapshot.use_extension(AmberSortedSnapshotExtension)


def test_many_sorted(snapshot):
    for i in range(25):
        assert i == snapshot


def test_sorted_serializer_orders_numeric_name_parts(tmp_path: Path) -> None:
    path = tmp_path / "sorted.ambr"
    collection = SnapshotCollection(location=str(path))
    for name in ("test.10", "test.2", "test.012", "test.alpha"):
        collection.add(Snapshot(name=name, data=repr(name)))

    AmberDataSerializerSorted.write_file(collection, merge=False, file_lock=False)

    written = path.read_text(encoding="utf-8")
    # Non-canonical numeric strings stay strings and sort before integer parts.
    # Canonical integers then sort by value, and leftover strings follow.
    assert written.index("# name: test.012\n") < written.index("# name: test.alpha\n")
    assert written.index("# name: test.alpha\n") < written.index("# name: test.2\n")
    assert written.index("# name: test.2\n") < written.index("# name: test.10\n")
