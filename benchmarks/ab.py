"""Run same-runner syrupy benchmarks for CI comparisons."""

from __future__ import annotations

import argparse
import subprocess
from collections.abc import Sequence
from pathlib import Path

from benchmarks.compare import PYTEST_ARGS


def _run(command: Sequence[str], *, cwd: Path) -> None:
    subprocess.run(list(command), cwd=cwd, check=True)


def sync_checkout(directory: Path) -> None:
    _run(["uv", "sync", "--locked", "--all-extras", "--dev"], cwd=directory)


def install_syrupy(project_dir: Path, syrupy_src: Path) -> None:
    _run(
        ["uv", "pip", "install", "--reinstall", "--no-deps", str(syrupy_src)],
        cwd=project_dir,
    )


def run_benchmarks(project_dir: Path, json_path: Path) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            "uv",
            "run",
            "--no-sync",
            "pytest",
            "benchmarks",
            f"--benchmark-json={json_path}",
            *PYTEST_ARGS,
        ],
        cwd=project_dir,
    )


def run_checkout_sandwich(
    *,
    baseline_dir: Path,
    candidate_dir: Path,
    output_dir: Path,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    sync_checkout(baseline_dir)
    run_benchmarks(baseline_dir, output_dir / "baseline.json")
    sync_checkout(candidate_dir)
    run_benchmarks(candidate_dir, output_dir / "candidate.json")
    run_benchmarks(baseline_dir, output_dir / "baseline-repeat.json")


def run_install_sandwich(
    *,
    baseline_src: Path,
    candidate_dir: Path,
    output_dir: Path,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    sync_checkout(candidate_dir)
    install_syrupy(candidate_dir, baseline_src)
    run_benchmarks(candidate_dir, output_dir / "baseline.json")
    install_syrupy(candidate_dir, candidate_dir)
    run_benchmarks(candidate_dir, output_dir / "candidate.json")
    install_syrupy(candidate_dir, baseline_src)
    run_benchmarks(candidate_dir, output_dir / "baseline-repeat.json")
    install_syrupy(candidate_dir, candidate_dir)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    checkouts = subparsers.add_parser(
        "checkouts",
        help="Benchmark two checkouts, each with its own environment.",
    )
    checkouts.add_argument("--baseline-dir", type=Path, required=True)
    checkouts.add_argument("--candidate-dir", type=Path, required=True)
    checkouts.add_argument("--output-dir", type=Path, required=True)

    installs = subparsers.add_parser(
        "installs",
        help="Benchmark the current harness against two syrupy installs.",
    )
    installs.add_argument("--baseline-src", type=Path, required=True)
    installs.add_argument("--candidate-dir", type=Path, required=True)
    installs.add_argument("--output-dir", type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "checkouts":
        run_checkout_sandwich(
            baseline_dir=args.baseline_dir.resolve(),
            candidate_dir=args.candidate_dir.resolve(),
            output_dir=args.output_dir.resolve(),
        )
        return 0
    run_install_sandwich(
        baseline_src=args.baseline_src.resolve(),
        candidate_dir=args.candidate_dir.resolve(),
        output_dir=args.output_dir.resolve(),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
