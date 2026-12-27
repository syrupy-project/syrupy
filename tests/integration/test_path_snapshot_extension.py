from pathlib import Path


def test_path_snapshot_extension_lifecycle(testdir):
    testdir.makepyfile(
        test_path_contents="""
        from pathlib import Path

        def test_file(snapshot, tmp_path):
            path = tmp_path / "generated.txt"
            path.write_text("hello syrupy\\n", encoding="utf-8")
            assert path == snapshot

        def test_directory(snapshot, tmp_path):
            (tmp_path / "a.txt").write_text("alpha\\n", encoding="utf-8")
            nested = tmp_path / "nested"
            nested.mkdir()
            (nested / "b.txt").write_text("beta\\n", encoding="utf-8")
            assert tmp_path == snapshot
        """
    )
    extension_args = [
        "--snapshot-default-extension",
        "syrupy.extensions.path.PathSnapshotExtension",
    ]

    result = testdir.runpytest("-v", "--snapshot-update", *extension_args)
    result.stdout.re_match_lines((r"2 snapshots generated\.",))
    assert result.ret == 0
    snapshot_dir = Path(testdir.tmpdir, "__snapshots__", "test_path_contents")
    file_snapshot = snapshot_dir / "test_file.path"
    directory_snapshot = snapshot_dir / "test_directory.path"
    assert file_snapshot.read_text(encoding="utf-8") == "hello syrupy\n"
    assert directory_snapshot.read_text(encoding="utf-8") == (
        "=== a.txt ===\nalpha\n\n=== nested/b.txt ===\nbeta\n"
    )

    result = testdir.runpytest("-v", *extension_args)
    result.stdout.re_match_lines((r"2 snapshots passed\.",))
    assert result.ret == 0

    file_snapshot.write_text("goodbye syrupy\n", encoding="utf-8")
    result = testdir.runpytest("-v", *extension_args)
    assert result.ret != 0
    output = result.stdout.str()
    assert "--- snapshot" in output
    assert "+++ received" in output
    assert "-goodbye syrupy" in output
    assert "+hello syrupy" in output
