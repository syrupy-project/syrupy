from pathlib import Path

import pytest

from benchmarks import ab


def test_parser_requires_command() -> None:
    with pytest.raises(SystemExit):
        ab.build_parser().parse_args([])


def test_sync_and_install_and_run_invoke_uv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[tuple[list[str], Path]] = []

    def fake_run(command: list[str], *, cwd: Path, check: bool) -> None:
        assert check is True
        commands.append((command, cwd))

    monkeypatch.setattr(ab.subprocess, "run", fake_run)

    project_dir = tmp_path / "project"
    syrupy_src = tmp_path / "src-tree"
    json_path = tmp_path / "out" / "results.json"
    ab.sync_checkout(project_dir)
    ab.install_syrupy(project_dir, syrupy_src)
    ab.run_benchmarks(project_dir, json_path)

    assert commands[0] == (
        ["uv", "sync", "--locked", "--all-extras", "--dev"],
        project_dir,
    )
    assert commands[1][0][:5] == ["uv", "pip", "install", "--reinstall", "--no-deps"]
    assert commands[2][0][:5] == ["uv", "run", "--no-sync", "pytest", "benchmarks"]
    assert json_path.parent.is_dir()


def test_run_checkout_sandwich_benchmarks_base_head_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, Path]] = []

    def fake_sync(directory: Path) -> None:
        calls.append(("sync", directory))

    def fake_run(directory: Path, json_path: Path) -> None:
        calls.append((json_path.name, directory))

    monkeypatch.setattr(ab, "sync_checkout", fake_sync)
    monkeypatch.setattr(ab, "run_benchmarks", fake_run)

    baseline_dir = tmp_path / "base"
    candidate_dir = tmp_path / "head"
    output_dir = tmp_path / "out"
    ab.run_checkout_sandwich(
        baseline_dir=baseline_dir,
        candidate_dir=candidate_dir,
        output_dir=output_dir,
    )

    assert calls == [
        ("sync", baseline_dir),
        ("baseline.json", baseline_dir),
        ("sync", candidate_dir),
        ("candidate.json", candidate_dir),
        ("baseline-repeat.json", baseline_dir),
    ]


def test_run_install_sandwich_swaps_syrupy_installs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, Path]] = []

    def fake_sync(directory: Path) -> None:
        calls.append(("sync", directory))

    def fake_install(project_dir: Path, syrupy_src: Path) -> None:
        calls.append(("install", syrupy_src))

    def fake_run(directory: Path, json_path: Path) -> None:
        calls.append((json_path.name, directory))

    monkeypatch.setattr(ab, "sync_checkout", fake_sync)
    monkeypatch.setattr(ab, "install_syrupy", fake_install)
    monkeypatch.setattr(ab, "run_benchmarks", fake_run)

    baseline_src = tmp_path / "baseline-src"
    candidate_dir = tmp_path / "main"
    output_dir = tmp_path / "out"
    ab.run_install_sandwich(
        baseline_src=baseline_src,
        candidate_dir=candidate_dir,
        output_dir=output_dir,
    )

    assert calls == [
        ("sync", candidate_dir),
        ("install", baseline_src),
        ("baseline.json", candidate_dir),
        ("install", candidate_dir),
        ("candidate.json", candidate_dir),
        ("install", baseline_src),
        ("baseline-repeat.json", candidate_dir),
        ("install", candidate_dir),
    ]


def test_main_dispatches_checkouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: dict[str, Path] = {}

    def fake_sandwich(**kwargs: Path) -> None:
        called.update(kwargs)

    monkeypatch.setattr(ab, "run_checkout_sandwich", fake_sandwich)

    assert (
        ab.main(
            [
                "checkouts",
                "--baseline-dir",
                str(tmp_path / "base"),
                "--candidate-dir",
                str(tmp_path / "head"),
                "--output-dir",
                str(tmp_path / "out"),
            ]
        )
        == 0
    )
    assert called["baseline_dir"] == (tmp_path / "base").resolve()


def test_main_dispatches_installs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: dict[str, Path] = {}

    def fake_sandwich(**kwargs: Path) -> None:
        called.update(kwargs)

    monkeypatch.setattr(ab, "run_install_sandwich", fake_sandwich)

    assert (
        ab.main(
            [
                "installs",
                "--baseline-src",
                str(tmp_path / "baseline-src"),
                "--candidate-dir",
                str(tmp_path / "main"),
                "--output-dir",
                str(tmp_path / "out"),
            ]
        )
        == 0
    )
    assert called["baseline_src"] == (tmp_path / "baseline-src").resolve()
