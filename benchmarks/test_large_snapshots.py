# type: ignore

# Large snapshot payloads. These guard the read/write paths behind
# syrupy-project/syrupy#837, #1156, and #841.
AMBER_SNAPSHOT_COUNT = 40
AMBER_PAYLOAD_SIZE = 20_000
SINGLE_FILE_COUNT = 30
SINGLE_FILE_PAYLOAD_SIZE = 50_000


def test_amber_large_file_reads(testdir, benchmark):
    """Read many large snapshots stored in one amber file."""
    testdir.makepyfile(
        test_large=f"""
            import pytest

            PAYLOAD = "x" * {AMBER_PAYLOAD_SIZE}

            @pytest.mark.parametrize("i", range({AMBER_SNAPSHOT_COUNT}))
            def test_payload(i, snapshot):
                assert PAYLOAD + str(i) == snapshot
        """
    )
    testdir.runpytest("--snapshot-update")

    benchmark(lambda: testdir.runpytest("test_large.py"))


def test_single_file_large_writes(testdir, benchmark):
    """Write many large single-file snapshots, which flush during the test."""
    testdir.makeconftest(
        """
        import pytest
        from syrupy.extensions.single_file import SingleFileSnapshotExtension

        @pytest.fixture
        def snapshot(snapshot):
            return snapshot.use_extension(SingleFileSnapshotExtension)
        """
    )
    testdir.makepyfile(
        test_large=f"""
            import pytest

            PAYLOAD = b"x" * {SINGLE_FILE_PAYLOAD_SIZE}

            @pytest.mark.parametrize("i", range({SINGLE_FILE_COUNT}))
            def test_payload(i, snapshot):
                assert PAYLOAD + bytes([i % 256]) == snapshot
        """
    )

    def write_snapshots():
        testdir.runpytest("test_large.py", "--snapshot-update")

    benchmark(write_snapshots)
