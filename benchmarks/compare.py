"""Compare pytest-benchmark JSON results from the same machine."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DRIFT_THRESHOLD = 1.15
DEFAULT_ALERT_THRESHOLD = 1.25
PYTEST_ARGS = (
    "--benchmark-warmup=on",
    "--benchmark-min-rounds=10",
    "--benchmark-max-time=3",
)


@dataclass(frozen=True)
class BenchmarkSample:
    name: str
    median: float
    rounds: int


@dataclass(frozen=True)
class ComparisonRow:
    name: str
    baseline_median: float | None
    candidate_median: float | None
    ratio: float | None
    note: str


@dataclass(frozen=True)
class Comparison:
    rows: tuple[ComparisonRow, ...]
    baseline_label: str
    candidate_label: str
    workload_changed: bool
    drift_ratio: float | None
    drift_threshold: float
    alert_threshold: float

    @property
    def drifted(self) -> bool:
        return self.drift_ratio is not None and self.drift_ratio >= self.drift_threshold

    @property
    def exceeded(self) -> tuple[ComparisonRow, ...]:
        return tuple(
            row
            for row in self.rows
            if row.ratio is not None and row.ratio >= self.alert_threshold
        )


def load_results(path: Path) -> dict[str, BenchmarkSample]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    benchmarks = payload.get("benchmarks")
    if not isinstance(benchmarks, list):
        raise TypeError(f"{path} does not contain a pytest-benchmark results list")

    results: dict[str, BenchmarkSample] = {}
    for bench in benchmarks:
        if not isinstance(bench, dict):
            raise TypeError(f"{path} contains a non-object benchmark entry")
        name = bench.get("fullname")
        stats = bench.get("stats")
        if not isinstance(name, str) or not isinstance(stats, dict):
            raise TypeError(f"{path} is missing benchmark name or stats")
        median = stats.get("median")
        rounds = stats.get("rounds")
        if not isinstance(median, int | float) or not isinstance(rounds, int):
            raise TypeError(f"{path} is missing median or rounds for {name}")
        results[name] = BenchmarkSample(name=name, median=float(median), rounds=rounds)
    return results


def _ratio(candidate: float, baseline: float) -> float:
    if baseline <= 0:
        raise ValueError("baseline median must be positive")
    return candidate / baseline


def _combined_baseline(
    first: Mapping[str, BenchmarkSample],
    repeat: Mapping[str, BenchmarkSample] | None,
) -> dict[str, BenchmarkSample]:
    if repeat is None:
        return dict(first)

    combined: dict[str, BenchmarkSample] = {}
    for name, sample in first.items():
        other = repeat.get(name)
        if other is None:
            combined[name] = sample
            continue
        combined[name] = BenchmarkSample(
            name=name,
            median=(sample.median + other.median) / 2,
            rounds=sample.rounds + other.rounds,
        )
    for name, sample in repeat.items():
        combined.setdefault(name, sample)
    return combined


def max_baseline_drift(
    first: Mapping[str, BenchmarkSample],
    repeat: Mapping[str, BenchmarkSample],
) -> float | None:
    ratios: list[float] = []
    for name, sample in first.items():
        other = repeat.get(name)
        if other is None:
            continue
        slower = max(sample.median, other.median)
        faster = min(sample.median, other.median)
        if faster <= 0:
            continue
        ratios.append(slower / faster)
    if not ratios:
        return None
    return max(ratios)


def compare_results(
    baseline: Mapping[str, BenchmarkSample],
    candidate: Mapping[str, BenchmarkSample],
    *,
    baseline_repeat: Mapping[str, BenchmarkSample] | None = None,
    baseline_label: str = "Baseline",
    candidate_label: str = "Candidate",
    workload_changed: bool = False,
    drift_threshold: float = DEFAULT_DRIFT_THRESHOLD,
    alert_threshold: float = DEFAULT_ALERT_THRESHOLD,
) -> Comparison:
    combined = _combined_baseline(baseline, baseline_repeat)
    names = sorted(set(combined) | set(candidate))
    rows: list[ComparisonRow] = []
    for name in names:
        baseline_sample = combined.get(name)
        candidate_sample = candidate.get(name)
        if baseline_sample is None and candidate_sample is None:
            continue
        if baseline_sample is None:
            rows.append(
                ComparisonRow(
                    name=name,
                    baseline_median=None,
                    candidate_median=candidate_sample.median
                    if candidate_sample is not None
                    else None,
                    ratio=None,
                    note="missing from baseline",
                )
            )
            continue
        if candidate_sample is None:
            rows.append(
                ComparisonRow(
                    name=name,
                    baseline_median=baseline_sample.median,
                    candidate_median=None,
                    ratio=None,
                    note="missing from candidate",
                )
            )
            continue
        rows.append(
            ComparisonRow(
                name=name,
                baseline_median=baseline_sample.median,
                candidate_median=candidate_sample.median,
                ratio=_ratio(candidate_sample.median, baseline_sample.median),
                note="",
            )
        )

    drift_ratio = (
        max_baseline_drift(baseline, baseline_repeat)
        if baseline_repeat is not None
        else None
    )
    return Comparison(
        rows=tuple(rows),
        baseline_label=baseline_label,
        candidate_label=candidate_label,
        workload_changed=workload_changed,
        drift_ratio=drift_ratio,
        drift_threshold=drift_threshold,
        alert_threshold=alert_threshold,
    )


def _format_seconds(value: float | None) -> str:
    if value is None:
        return "—"
    milliseconds = value * 1000
    if milliseconds >= 100:
        return f"{milliseconds:.1f} ms"
    return f"{milliseconds:.2f} ms"


def _format_ratio(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.2f}"


def render_markdown(comparison: Comparison, *, title: str) -> str:
    lines = [
        f"# {title}",
        "",
        (
            "Times are median durations from the same runner. "
            "A ratio above 1 means the candidate is slower than the baseline."
        ),
        "",
        (
            f"| Benchmark | {comparison.baseline_label} | "
            f"{comparison.candidate_label} | Ratio |"
        ),
        "|-|-|-|-|",
    ]
    for row in comparison.rows:
        note = f" ({row.note})" if row.note else ""
        lines.append(
            "| "
            f"`{row.name}`{note} | "
            f"{_format_seconds(row.baseline_median)} | "
            f"{_format_seconds(row.candidate_median)} | "
            f"{_format_ratio(row.ratio)} |"
        )

    lines.append("")
    if comparison.workload_changed:
        lines.append(
            "Benchmark files changed in this comparison. "
            "Ratios may reflect workload edits as well as runtime changes."
        )
        lines.append("")
    if comparison.drifted and comparison.drift_ratio is not None:
        lines.append(
            "The two baseline runs differed by up to "
            f"{comparison.drift_ratio:.2f}x. "
            "The runner moved during the job, so treat small ratios with caution."
        )
        lines.append("")
    elif comparison.drift_ratio is not None:
        lines.append(
            "The two baseline runs stayed within "
            f"{comparison.drift_ratio:.2f}x of each other."
        )
        lines.append("")
    if comparison.exceeded:
        names = ", ".join(f"`{row.name}`" for row in comparison.exceeded)
        lines.append(
            "These benchmarks were slower than the alert threshold of "
            f"{comparison.alert_threshold:.2f}: {names}."
        )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compare pytest-benchmark JSON files from one machine."
    )
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--baseline-repeat", type=Path)
    parser.add_argument("--baseline-label", default="Baseline")
    parser.add_argument("--candidate-label", default="Candidate")
    parser.add_argument("--title", default="Benchmark comparison")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workload-changed", action="store_true")
    parser.add_argument(
        "--drift-threshold", type=float, default=DEFAULT_DRIFT_THRESHOLD
    )
    parser.add_argument(
        "--alert-threshold", type=float, default=DEFAULT_ALERT_THRESHOLD
    )
    parser.add_argument(
        "--fail-on-alert",
        action="store_true",
        help="Exit with status 1 when any ratio meets the alert threshold.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    comparison = compare_results(
        load_results(args.baseline),
        load_results(args.candidate),
        baseline_repeat=(
            load_results(args.baseline_repeat) if args.baseline_repeat else None
        ),
        baseline_label=args.baseline_label,
        candidate_label=args.candidate_label,
        workload_changed=args.workload_changed,
        drift_threshold=args.drift_threshold,
        alert_threshold=args.alert_threshold,
    )
    markdown = render_markdown(comparison, title=args.title)
    if args.output:
        args.output.write_text(markdown, encoding="utf-8")
    else:
        sys.stdout.write(markdown)
    if args.fail_on_alert and comparison.exceeded:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
