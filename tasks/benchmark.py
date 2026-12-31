import sys
from pathlib import Path

from invoke import task

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks.compare import PYTEST_ARGS


@task()
def benchmark(ctx, report=False):
    """
    Run and generate benchmarks for current code
    """

    args = " ".join(("--benchmark-json=benchmarks.json", *PYTEST_ARGS))
    ctx.run(f"pytest benchmarks {args}")
