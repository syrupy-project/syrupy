"""NumPy plugin for Syrupy Amber serializer."""

from typing import TYPE_CHECKING, Any

import numpy as np

from syrupy.extensions.amber.serializer import (
    AmberDataSerializer,
    AmberDataSerializerPlugin,
)
from syrupy.types import SerializableData

if TYPE_CHECKING:
    from syrupy.types import PropertyName


def _numpy_value_getter(
    data: "SerializableData", prop: "PropertyName"
) -> "SerializableData":
    if prop == "dtype":
        return str(data.dtype)
    if prop == "shape":
        return tuple(int(dim) for dim in data.shape)
    if prop == "data":
        return data.tolist()
    if prop == "item":
        return data.item()
    raise KeyError(prop)


class NumpyPlugin(AmberDataSerializerPlugin):
    """Serialize NumPy ndarrays and scalars using Amber format."""

    @classmethod
    def is_data_serializable(cls, data: "SerializableData") -> bool:
        """Check if the data is a NumPy ndarray or scalar."""
        # MaskedArray is an ndarray subclass, but ``tolist()`` drops the mask
        # and would snapshot masked values as ``None``.
        if isinstance(data, np.ma.MaskedArray):
            return False
        return isinstance(data, (np.ndarray, np.generic))

    @classmethod
    def serialize(cls, data: "SerializableData", **kwargs: Any) -> str:
        """Serialize a NumPy value into Amber format.

        Arrays are represented as nested lists with dtype and shape preserved.
        Scalars include dtype alongside the Python ``item()`` value.
        """
        keys: list[PropertyName] = (
            ["dtype", "item"]
            if isinstance(data, np.generic)
            else ["dtype", "shape", "data"]
        )
        return AmberDataSerializer.serialize_custom_iterable(
            data=data,
            resolve_entries=(keys, _numpy_value_getter, None),
            separator="=",
            **kwargs,
        )
