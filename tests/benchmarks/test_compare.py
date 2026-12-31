import json
from pathlib import Path

import pytest

from benchmarks.compare import (
    BenchmarkSample,
    compare_results,
    load_results,
    main,
    render_markdown,
)


def _samples(benches: dict[str, tuple[float, int]]) -> dict[str, BenchmarkSample]:
    return {
        name: BenchmarkSample(name=name, median=median, rounds=rounds)
        for name, (median, rounds) in benches.items()
    }


def _write_results(path: Path, benches: dict[str, tuple[float, int]]) -> Path:
    payload = {
        "benchmarks": [
            {
                "fullname": name,
                "stats": {"median": median, "rounds": rounds},
            }
            for name, (median, rounds) in benches.items()
        ]
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_load_results_reads_median_and_rounds(tmp_path: Path) -> None:
    path = _write_results(
        tmp_path / "results.json",
        {"benchmarks/test_standard.py::test_standard": (0.5, 10)},
    )

    results = load_results(path)

    sample = results["benchmarks/test_standard.py::test_standard"]
    assert sample.median == 0.5
    assert sample.rounds == 10


def test_load_results_rejects_invalid_payload(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{}", encoding="utf-8")

    with pytest.raises(TypeError, match="results list"):
        load_results(path)


def test_load_results_rejects_incomplete_entry(tmp_path: Path) -> None:
    path = tmp_path / "incomplete.json"
    path.write_text(
        json.dumps({"benchmarks": [{"fullname": "bench"}]}), encoding="utf-8"
    )

    with pytest.raises(TypeError, match="missing benchmark name or stats"):
        load_results(path)


def test_load_results_rejects_non_object_entry(tmp_path: Path) -> None:
    path = tmp_path / "non-object.json"
    path.write_text(json.dumps({"benchmarks": ["bench"]}), encoding="utf-8")

    with pytest.raises(TypeError, match="non-object"):
        load_results(path)


def test_load_results_rejects_missing_median(tmp_path: Path) -> None:
    path = tmp_path / "missing-median.json"
    path.write_text(
        json.dumps({"benchmarks": [{"fullname": "bench", "stats": {"rounds": 10}}]}),
        encoding="utf-8",
    )

    with pytest.raises(TypeError, match="missing median or rounds"):
        load_results(path)


def test_compare_results_uses_median_ratio() -> None:
    comparison = compare_results(
        _samples({"bench": (0.10, 10)}),
        _samples({"bench": (0.12, 10)}),
    )

    assert comparison.rows[0].ratio == pytest.approx(1.2)
    assert comparison.exceeded == ()


def test_compare_results_averages_sandwich_baseline() -> None:
    comparison = compare_results(
        _samples({"bench": (0.10, 10)}),
        _samples({"bench": (0.12, 10)}),
        baseline_repeat=_samples({"bench": (0.14, 10)}),
    )

    assert comparison.rows[0].baseline_median == pytest.approx(0.12)
    assert comparison.rows[0].ratio == pytest.approx(1.0)
    assert comparison.drift_ratio == pytest.approx(1.4)
    assert comparison.drifted is True


def test_compare_results_marks_missing_cases() -> None:
    comparison = compare_results(
        _samples({"old": (0.10, 10)}),
        _samples({"new": (0.11, 10)}),
    )
    notes = {row.name: row.note for row in comparison.rows}

    assert notes["old"] == "missing from candidate"
    assert notes["new"] == "missing from baseline"


def test_compare_results_reports_no_drift_without_overlap() -> None:
    comparison = compare_results(
        _samples({"old": (0.10, 10)}),
        _samples({"old": (0.10, 10)}),
        baseline_repeat=_samples({"new": (0.11, 10)}),
    )

    assert comparison.drift_ratio is None
    assert comparison.drifted is False


def test_render_markdown_formats_missing_and_short_times() -> None:
    comparison = compare_results(
        _samples({"old": (0.05, 10)}),
        _samples({"new": (0.05, 10)}),
    )

    markdown = render_markdown(comparison, title="Benchmark")

    assert "50.00 ms" in markdown
    assert "—" in markdown
    assert "missing from candidate" in markdown


def test_compare_results_rejects_non_positive_baseline() -> None:
    with pytest.raises(ValueError, match="positive"):
        compare_results(
            _samples({"bench": (0.0, 10)}),
            _samples({"bench": (0.12, 10)}),
        )


def test_render_markdown_includes_workload_and_alert_notes() -> None:
    comparison = compare_results(
        _samples({"bench": (0.10, 10)}),
        _samples({"bench": (0.13, 10)}),
        baseline_repeat=_samples({"bench": (0.10, 10)}),
        workload_changed=True,
        alert_threshold=1.25,
    )

    markdown = render_markdown(comparison, title="Benchmark")

    assert "Benchmark files changed" in markdown
    assert "alert threshold of 1.25" in markdown
    assert "`bench`" in markdown
    assert "stayed within 1.00x" in markdown
    assert comparison.exceeded[0].name == "bench"


def test_cli_writes_markdown_and_can_fail_on_alert(tmp_path: Path) -> None:
    baseline = _write_results(tmp_path / "baseline.json", {"bench": (0.10, 10)})
    candidate = _write_results(tmp_path / "candidate.json", {"bench": (0.13, 10)})
    output = tmp_path / "comment.md"

    exit_code = main(
        [
            "--baseline",
            str(baseline),
            "--candidate",
            str(candidate),
            "--output",
            str(output),
            "--fail-on-alert",
        ]
    )

    assert exit_code == 1
    assert "1.30" in output.read_text(encoding="utf-8")


def test_cli_accepts_baseline_repeat(tmp_path: Path) -> None:
    baseline = _write_results(tmp_path / "baseline.json", {"bench": (0.10, 10)})
    repeat = _write_results(tmp_path / "repeat.json", {"bench": (0.12, 10)})
    candidate = _write_results(tmp_path / "candidate.json", {"bench": (0.11, 10)})
    output = tmp_path / "comment.md"

    assert (
        main(
            [
                "--baseline",
                str(baseline),
                "--baseline-repeat",
                str(repeat),
                "--candidate",
                str(candidate),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert "1.00" in output.read_text(encoding="utf-8")


def test_cli_succeeds_when_under_threshold(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline = _write_results(tmp_path / "baseline.json", {"bench": (0.10, 10)})
    candidate = _write_results(tmp_path / "candidate.json", {"bench": (0.11, 10)})

    assert (
        main(
            [
                "--baseline",
                str(baseline),
                "--candidate",
                str(candidate),
                "--fail-on-alert",
            ]
        )
        == 0
    )
    assert "1.10" in capsys.readouterr().out
