# type: ignore

# Session-finish unused detection under partial selection. Complements
# test_partial_selection_teardown, which uses single-file snapshots.
AMBER_PARAM_COUNT = 1000
SPLIT_FILE_COUNT = 40
SPLIT_TESTS_PER_FILE = 10
SIMILAR_FILE_COUNT = 40


def _write_amber_params(testdir, count: int) -> None:
    testdir.makeini("[pytest]\nmarkers =\n    slow: slow tests\n")
    testdir.makepyfile(
        test_many=f"""
            import pytest

            def _param(i):
                if i % 4 == 0:
                    return i
                return pytest.param(i, marks=pytest.mark.slow)

            @pytest.mark.parametrize("i", [_param(i) for i in range({count})])
            def test_many(i, snapshot):
                assert i == snapshot
        """
    )


def test_amber_partial_marker_teardown(testdir, benchmark):
    """
    Unused detection after ``-m`` deselects most parameters of one amber file.

    A ran sibling used to make the deselected parameter look selected, which is
    the matching path that keeps those snapshots after #1387.
    """
    _write_amber_params(testdir, AMBER_PARAM_COUNT)
    testdir.runpytest("--snapshot-update")

    benchmark(lambda: testdir.runpytest("-m", "not slow", "--snapshot-warn-unused"))


SPLIT_CONFTEST = """
    import pytest

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(config, items):
        keep = [item for index, item in enumerate(items) if index % 4 == 0]
        deselected = [item for index, item in enumerate(items) if index % 4]
        if deselected:
            config.hook.pytest_deselected(items=deselected)
            items[:] = keep
"""


def _write_split_suite(testdir) -> None:
    files = {}
    for file_index in range(SPLIT_FILE_COUNT):
        files[f"test_split_{file_index}"] = "\n".join(
            (
                f"def test_{file_index}_{test_index}(snapshot):\n"
                f"    assert {test_index} == snapshot\n"
            )
            for test_index in range(SPLIT_TESTS_PER_FILE)
        )
    testdir.makepyfile(**files)
    testdir.runpytest("--snapshot-update")
    testdir.makeconftest(SPLIT_CONFTEST)


def test_amber_partial_split_teardown(testdir, benchmark):
    """
    Unused detection when a shard deselects most collected tests.

    Mirrors pytest-split: collected items are the whole suite, selected items
    are one shard. See syrupy-project/syrupy#1193.
    """
    _write_split_suite(testdir)

    benchmark(lambda: testdir.runpytest("--snapshot-warn-unused"))


def test_amber_partial_split_xdist_teardown(testdir, benchmark):
    """Same shard-like deselection as above, with pytest-xdist workers."""
    _write_split_suite(testdir)

    benchmark(
        lambda: testdir.runpytest("--numprocesses", "2", "--snapshot-warn-unused")
    )


def test_unused_many_similar_files(testdir, benchmark):
    """
    Unused matching across many similarly named test files.

    Guards the basename narrowing from syrupy-project/syrupy#1207: each unused
    snapshot should only be compared with tests from a plausible owner file.
    """
    files = {}
    for index in range(SIMILAR_FILE_COUNT):
        files[f"test_mod_{index}"] = (
            f"def test_case(snapshot):\n    assert {index} == snapshot\n"
            f"def test_case_extra(snapshot):\n    assert {index} == snapshot\n"
        )
    testdir.makepyfile(**files)
    testdir.runpytest("--snapshot-update")

    # Drop one test from every file so each collection has an unused snapshot.
    for index in range(SIMILAR_FILE_COUNT):
        testdir.makepyfile(
            **{
                f"test_mod_{index}": (
                    f"def test_case(snapshot):\n    assert {index} == snapshot\n"
                )
            }
        )

    benchmark(lambda: testdir.runpytest("--snapshot-warn-unused"))
