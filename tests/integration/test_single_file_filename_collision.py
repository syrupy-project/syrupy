from pathlib import Path

import pytest


def test_single_file_snapshot_filename_collision(pytester):
    """Ids that differ only in stripped characters must not share one snapshot."""
    pytester.makepyfile(
        test_collision="""
        import pytest
        from syrupy.extensions.single_file import SingleFileSnapshotExtension

        class CustomExtension(SingleFileSnapshotExtension):
            _write_mode = "t"
            file_extension = "txt"

        @pytest.fixture
        def snapshot(snapshot):
            return snapshot.use_extension(CustomExtension)

        @pytest.mark.parametrize("value", ["one", "two"], ids=["a/b", "a:b"])
        def test_collide(value, snapshot):
            assert value == snapshot
        """
    )

    result = pytester.runpytest("--snapshot-update", "-q")
    result.assert_outcomes(passed=1, failed=1)
    output = result.stdout.str() + result.stderr.str()
    assert "Snapshot file collision" in output
    assert "test_collide[a/b]" in output
    assert "test_collide[a:b]" in output
    assert "test_collide[ab].txt" in output
    assert "pytest.mark.parametrize" in output


def test_distinct_single_file_snapshot_names_still_work(pytester):
    """Ids that differ in kept characters keep one snapshot file each."""
    test_file = pytester.makepyfile(
        test_distinct="""
        import pytest
        from syrupy.extensions.single_file import SingleFileSnapshotExtension

        class CustomExtension(SingleFileSnapshotExtension):
            _write_mode = "t"
            file_extension = "txt"

        @pytest.fixture
        def snapshot(snapshot):
            return snapshot.use_extension(CustomExtension)

        @pytest.mark.parametrize("value", ["one", "two"], ids=["a-b", "a-b-c"])
        def test_distinct(value, snapshot):
            assert value == snapshot
        """
    )

    result = pytester.runpytest("--snapshot-update", "-q")
    result.assert_outcomes(passed=2)
    assert result.ret == 0

    snapshot_dir = Path(test_file).parent / "__snapshots__" / "test_distinct"
    names = sorted(path.name for path in snapshot_dir.iterdir())
    assert names == ["test_distinct[a-b-c].txt", "test_distinct[a-b].txt"]
