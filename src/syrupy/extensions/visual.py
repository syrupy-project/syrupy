from gettext import gettext
from io import BytesIO
from pathlib import Path
from typing import (
    TYPE_CHECKING,
)

from syrupy.extensions.image import PNGImageSnapshotExtension

try:
    from PIL import Image
    from pixelmatch import pixelmatch
except ImportError as exc:
    raise ImportError(
        gettext(
            "VisualPNGSnapshotExtension requires the optional visual dependencies. "
            "Install them with: pip install 'syrupy[visual]'"
        )
    ) from exc

if TYPE_CHECKING:
    from syrupy.data import SnapshotCollection
    from syrupy.types import (
        SerializableData,
        SerializedData,
    )


class VisualPNGSnapshotExtension(PNGImageSnapshotExtension):
    """
    PNG snapshot extension that compares images with pixelmatch.

    On mismatch, writes ``<stem>.received.png`` (actual) and ``<stem>.diff.png``
    next to the snapshot. Configure ``threshold`` and ``max_diff_pixels`` by
    subclassing.
    """

    threshold: float = 0.1
    max_diff_pixels: int = 0

    def __init__(self) -> None:
        self._snapshot_location: str | None = None

    def is_snapshot_location(self, *, location: str) -> bool:
        name = Path(location).name
        if ".received." in name or ".diff." in name:
            return False
        return super().is_snapshot_location(location=location)

    def read_snapshot_data_from_location(
        self, *, snapshot_location: str, snapshot_name: str, session_id: str
    ) -> "SerializedData | None":
        self._snapshot_location = snapshot_location
        return super().read_snapshot_data_from_location(
            snapshot_location=snapshot_location,
            snapshot_name=snapshot_name,
            session_id=session_id,
        )

    def matches(
        self,
        *,
        serialized_data: "SerializableData",
        snapshot_data: "SerializableData",
    ) -> bool:
        if not isinstance(serialized_data, bytes) or not isinstance(
            snapshot_data, bytes
        ):
            return False

        img_received = Image.open(BytesIO(serialized_data)).convert("RGBA")
        img_snapshot = Image.open(BytesIO(snapshot_data)).convert("RGBA")

        diff_image: Image.Image | None = None
        if img_received.size != img_snapshot.size:
            diff_count = self.max_diff_pixels + 1
            diff_image = Image.new("RGBA", img_snapshot.size, (255, 0, 0, 255))
        else:
            width, height = img_snapshot.size
            diff_buf = bytearray(width * height * 4)
            diff_count = pixelmatch(
                img_snapshot.tobytes(),
                img_received.tobytes(),
                width,
                height,
                diff_buf,  # type: ignore[arg-type]
                threshold=self.threshold,
            )
            diff_image = Image.frombytes("RGBA", (width, height), bytes(diff_buf))

        matched = diff_count <= self.max_diff_pixels
        if matched:
            self._delete_sidecar_files(self._snapshot_location)
        else:
            self._write_sidecar_files(
                snapshot_location=self._snapshot_location,
                received=serialized_data,
                diff_image=diff_image,
            )
        return matched

    @classmethod
    def write_snapshot_collection(
        cls,
        *,
        snapshot_collection: "SnapshotCollection",
        name_order: dict[str, int] | None = None,
    ) -> None:
        super().write_snapshot_collection(
            snapshot_collection=snapshot_collection, name_order=name_order
        )
        cls._delete_sidecar_files(snapshot_collection.location)

    @classmethod
    def _sidecar_paths(cls, snapshot_location: str) -> tuple[Path, Path]:
        path = Path(snapshot_location)
        return (
            path.with_name(f"{path.stem}.received.png"),
            path.with_name(f"{path.stem}.diff.png"),
        )

    @classmethod
    def _delete_sidecar_files(cls, snapshot_location: str | None) -> None:
        if not snapshot_location:
            return
        for sidecar in cls._sidecar_paths(snapshot_location):
            sidecar.unlink(missing_ok=True)

    @classmethod
    def _write_sidecar_files(
        cls,
        *,
        snapshot_location: str | None,
        received: bytes,
        diff_image: Image.Image,
    ) -> None:
        if not snapshot_location:
            return
        received_path, diff_path = cls._sidecar_paths(snapshot_location)
        received_path.write_bytes(received)
        diff_image.save(diff_path, format="PNG")
