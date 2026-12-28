from gettext import gettext

from syrupy.types import SerializedData


class SnapshotDoesNotExist(Exception):
    """Snapshot does not exist"""


class FailedToLoadModuleMember(Exception):
    """Failed to load specific member in a module"""


class TaintedSnapshotError(Exception):
    """The snapshot needs to be regenerated."""

    snapshot_data: SerializedData | None

    def __init__(self, snapshot_data: SerializedData | None = None) -> None:
        super().__init__()
        self.snapshot_data = snapshot_data


class SnapshotFileCollisionError(Exception):
    """Two tests map to the same single-file snapshot."""

    def __init__(self, *, path: str, existing: str, incoming: str) -> None:
        super().__init__(
            gettext(
                "Snapshot file collision: two tests map to the same snapshot file.\n"
                "  file:     {path}\n"
                "  existing: {existing}\n"
                "  incoming: {incoming}\n"
                "SingleFileSnapshotExtension removes characters that cannot appear in a "
                "file name (\\ / ? * : | \" < >) and control characters, so "
                "parametrization ids that differ only in those characters share one "
                "snapshot file, and each test would compare against the other's value.\n"
                "Give the parametrizations ids that differ in other characters, for "
                "example by passing ids=... to pytest.mark.parametrize."
            ).format(path=path, existing=existing, incoming=incoming)
        )
