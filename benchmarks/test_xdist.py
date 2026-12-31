# type: ignore

# Unused detection and report merge under pytest-xdist.
# See syrupy-project/syrupy#1188 and #1294.
XDIST_SNAPSHOT_COUNT = 400


def test_xdist_unused_merge(testdir, benchmark):
    """Full-suite unused detection after workers report used snapshots."""
    testdir.makepyfile(
        test_xdist=f"""
            import pytest

            @pytest.mark.parametrize("i", range({XDIST_SNAPSHOT_COUNT}))
            def test_many(i, snapshot):
                assert i == snapshot
        """
    )
    testdir.runpytest("--snapshot-update")

    benchmark(
        lambda: testdir.runpytest("--numprocesses", "2", "--snapshot-warn-unused")
    )
