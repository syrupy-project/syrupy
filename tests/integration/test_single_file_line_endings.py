import pytest


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_text_mode_snapshot_matches_after_update(testdir, plugin_args, newline):
    """A text snapshot is read with universal newlines, so it is written with ``\\n``."""
    testdir.makepyfile(
        test_file=f"""
        from syrupy.extensions.single_file import SingleFileSnapshotExtension, WriteMode

        class CSVSnapshotExtension(SingleFileSnapshotExtension):
            _write_mode = WriteMode.TEXT
            file_extension = "csv"

        def test_csv(snapshot):
            data = {newline!r}.join(["id,name", "1,Ana", ""])
            assert data == snapshot(extension_class=CSVSnapshotExtension)
        """
    )

    result = testdir.runpytest("-v", "--snapshot-update", *plugin_args)
    result.stdout.re_match_lines((r"1 snapshot generated\.",))
    assert result.ret == 0

    result = testdir.runpytest("-v", *plugin_args)
    result.stdout.re_match_lines((r"1 snapshot passed\.",))
    assert result.ret == 0
