"""Pandas plugin for Syrupy Amber serializer."""

from typing import TYPE_CHECKING, Any

import pandas as pd  # type: ignore[import-untyped]

from syrupy.extensions.amber.serializer import (
    AmberDataSerializer,
    AmberDataSerializerPlugin,
)
from syrupy.types import SerializableData

if TYPE_CHECKING:
    from syrupy.types import PropertyName


def _index_values(index: Any) -> "SerializableData":
    return index.tolist()


def _index_names(index: Any) -> "SerializableData":
    return list(index.names)


def _pandas_value_getter(
    data: "SerializableData", prop: "PropertyName"
) -> "SerializableData":
    if isinstance(data, pd.DataFrame):
        if prop == "index":
            return _index_values(data.index)
        if prop == "index_names":
            return _index_names(data.index)
        if prop == "columns":
            return _index_values(data.columns)
        if prop == "columns_names":
            return _index_names(data.columns)
        if prop == "dtypes":
            return [str(dtype) for dtype in data.dtypes.tolist()]
        if prop == "data":
            # object dtype keeps per-column Python types (avoids numeric upcasting)
            return data.to_numpy(dtype=object, copy=False).tolist()
        raise KeyError(prop)

    if isinstance(data, pd.Series):
        if prop == "name":
            return data.name
        if prop == "index":
            return _index_values(data.index)
        if prop == "index_names":
            return _index_names(data.index)
        if prop == "dtype":
            return str(data.dtype)
        if prop == "data":
            return data.tolist()
        raise KeyError(prop)

    raise TypeError(f"Unsupported pandas type: {type(data)!r}")


class PandasPlugin(AmberDataSerializerPlugin):
    """Serialize pandas DataFrame and Series values using Amber format."""

    @classmethod
    def is_data_serializable(cls, data: "SerializableData") -> bool:
        """Check if the data is a pandas DataFrame or Series."""
        return isinstance(data, (pd.DataFrame, pd.Series))

    @classmethod
    def serialize(cls, data: "SerializableData", **kwargs: Any) -> str:
        """Serialize a pandas DataFrame or Series into Amber format.

        Column and index ordering follow the object's current order.
        """
        if isinstance(data, pd.DataFrame):
            keys: list[PropertyName] = [
                "index",
                "index_names",
                "columns",
                "columns_names",
                "dtypes",
                "data",
            ]
        else:
            keys = ["name", "index", "index_names", "dtype", "data"]

        return AmberDataSerializer.serialize_custom_iterable(
            data=data,
            resolve_entries=(keys, _pandas_value_getter, None),
            separator="=",
            **kwargs,
        )
