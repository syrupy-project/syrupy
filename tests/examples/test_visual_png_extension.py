"""
Example: Visual PNG Snapshot Extension

Requires the optional ``syrupy[visual]`` extra (pillow + pixelmatch).
On mismatch, syrupy writes ``.received.png`` and ``.diff.png`` next to the
snapshot for easier visual review.
"""

from io import BytesIO

import pytest
from PIL import Image

from syrupy.extensions.visual import VisualPNGSnapshotExtension


def _solid_png(color: tuple[int, int, int, int]) -> bytes:
    buffer = BytesIO()
    Image.new("RGBA", (8, 8), color).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture
def snapshot_png(snapshot):
    return snapshot.use_extension(VisualPNGSnapshotExtension)


def test_visual_png(snapshot_png):
    assert _solid_png((70, 130, 180, 255)) == snapshot_png
