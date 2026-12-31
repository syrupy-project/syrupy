"""Regression tests for snapshot selection with pytest test selection flags.

See https://github.com/syrupy-project/syrupy/issues/770: a negated keyword
expression such as ``-k 'not one'`` deselects the matching test, and its
snapshot must not be reported (or deleted) as obsolete.

See https://github.com/syrupy-project/syrupy/issues/1386: ``-m``, ``--deselect``,
and some ``-k`` expressions can deselect tests without the snapshot name
reflecting that selection.
"""

from pathlib import Path

import pytest

CONTENT = """
import pytest

@pytest.mark.parametrize("param", ["one", "two", "three"])
def test_parametrized(param, snapshot):
    assert param == snapshot
"""


def assert_selection_outcomes(result, plugin_args, *, passed, deselected=0):
    if plugin_args == ["--numprocesses", "2"]:
        result.assert_outcomes(passed=passed)
    else:
        outcomes = {"passed": passed}
        if deselected:
            outcomes["deselected"] = deselected
        result.assert_outcomes(**outcomes)


@pytest.fixture
def testfile(testdir):
    testdir.makepyfile(test_file=CONTENT)
    result = testdir.runpytest("-v", "--snapshot-update")
    result.stdout.re_match_lines((r"3 snapshots generated\.",))
    return testdir


def test_positive_keyword_filter(testfile, plugin_args):
    result = testfile.runpytest("-v", "-k", "one", *plugin_args)
    result.stdout.re_match_lines((r"1 snapshot passed\.",))
    assert "snapshot unused" not in result.stdout.str()


def test_negated_keyword_filter(testfile, plugin_args):
    result = testfile.runpytest("-v", "-k", "not one", *plugin_args)
    result.stdout.re_match_lines((r"2 snapshots passed\.",))
    assert "snapshot unused" not in result.stdout.str()


def test_negated_keyword_filter_update_keeps_snapshot(testfile, plugin_args):
    result = testfile.runpytest(
        "-v", "--snapshot-update", "-k", "not one", *plugin_args
    )
    assert "Deleted" not in result.stdout.str()

    snapshot_file = Path(testfile.tmpdir, "__snapshots__", "test_file.ambr")
    assert "test_parametrized[one]" in snapshot_file.read_text()


@pytest.fixture
def marked_testfile(testdir):
    testdir.makeini("[pytest]\nmarkers = slow")
    testdir.makepyfile(
        test_file=CONTENT.replace(
            '"two"', 'pytest.param("two", marks=pytest.mark.slow)'
        ),
        test_other_file="def test_other(snapshot): assert 1 == snapshot",
    )
    result = testdir.runpytest("-v", "--snapshot-update")
    result.stdout.re_match_lines((r"4 snapshots generated\.",))
    return testdir


def _read_snapshots(testdir):
    snapshot_dir = Path(testdir.tmpdir, "__snapshots__")
    return {path.name: path.read_text() for path in snapshot_dir.iterdir()}


@pytest.mark.parametrize(
    "selection",
    [
        # pytest matches keywords case-insensitively, and also against marker
        # and file names, none of which can be read from a snapshot name.
        ("-k", "not ONE"),
        ("-k", "not slow"),
        ("-k", "not test_other_file"),
        ("-m", "not slow"),
        ("--deselect", "test_file.py::test_parametrized[two]"),
    ],
    ids=" ".join,
)
def test_deselected_tests_keep_their_snapshots(marked_testfile, selection, plugin_args):
    before = _read_snapshots(marked_testfile)

    result = marked_testfile.runpytest("-v", *selection, *plugin_args)
    assert_selection_outcomes(result, plugin_args, passed=3, deselected=1)
    assert "snapshot unused" not in result.stdout.str()

    marked_testfile.runpytest("-v", "--snapshot-update", *selection, *plugin_args)
    assert _read_snapshots(marked_testfile) == before


def test_tests_removed_by_conftest_keep_their_snapshots(marked_testfile, plugin_args):
    """conftest hooks run before syrupy's, and need not report what they remove."""
    before = _read_snapshots(marked_testfile)
    marked_testfile.makeconftest(
        """
        def pytest_collection_modifyitems(items):
            items[:] = [item for item in items if "one" in item.name]
        """
    )

    result = marked_testfile.runpytest("-v", "--snapshot-update", *plugin_args)
    assert_selection_outcomes(result, plugin_args, passed=1)
    assert _read_snapshots(marked_testfile) == before


def test_removed_parameter_is_unused_only_when_all_parameters_run(
    marked_testfile, plugin_args
):
    marked_testfile.makepyfile(
        test_file=CONTENT.replace('"two", "three"', '"two"'),
    )

    marked_testfile.runpytest("-v", "--snapshot-update", "-k", "not two", *plugin_args)
    assert "[three]" in _read_snapshots(marked_testfile)["test_file.ambr"]

    result = marked_testfile.runpytest("-v", "--snapshot-update", *plugin_args)
    result.stdout.re_match_lines((r".*1 unused snapshot deleted\.",))
    assert "[three]" not in _read_snapshots(marked_testfile)["test_file.ambr"]
