"""Tests for Amber serializer plugins (attrs, Pydantic, NumPy, pandas)."""

from dataclasses import dataclass

import attr
import numpy as np
import pandas as pd
import pytest
from pydantic import BaseModel

from syrupy.extensions.amber import AmberSnapshotExtension, optional_plugins
from syrupy.extensions.amber.attrs_plugin import AttrsPlugin
from syrupy.extensions.amber.numpy_plugin import NumpyPlugin, _numpy_value_getter
from syrupy.extensions.amber.pandas_plugin import PandasPlugin, _pandas_value_getter
from syrupy.extensions.amber.pydantic_plugin import PydanticPlugin
from syrupy.extensions.amber.serializer import AmberDataSerializer


# region Data Classes
@attr.s
class AttrsPoint:
    x = attr.ib()
    y = attr.ib()


@dataclass
class DataclassPoint:
    x: int
    y: int


class PydanticPoint(BaseModel):
    x: int
    y: int


class Inner(BaseModel):
    val: int


class ComplexModel(BaseModel):
    """Complex Pydantic model for testing nested structures.

    Note: make sure field names are not sorted alphabetically to test ordering.
    """

    values: list[Inner]

    start: PydanticPoint
    end: PydanticPoint

    mapping: dict[str, Inner]


@dataclass
class Middle:
    inner: Inner
    other: str


@attr.s
class Outer:
    middle = attr.ib()
    tags = attr.ib(factory=list)


# endregion


# region Serializers
class AttrsSerializer(AmberDataSerializer):
    serializer_plugins = [AttrsPlugin]


class PydanticSerializer(AmberDataSerializer):
    serializer_plugins = [PydanticPlugin]


class MixedSerializer(AmberDataSerializer):
    serializer_plugins = [AttrsPlugin, PydanticPlugin]


class NumpySerializer(AmberDataSerializer):
    serializer_plugins = [NumpyPlugin]


# endregion


# region Extensions
class AmberAttrsExtension(AmberSnapshotExtension):
    serializer_class = AttrsSerializer


class AmberPydanticExtension(AmberSnapshotExtension):
    serializer_class = PydanticSerializer


class AmberMixedExtension(AmberSnapshotExtension):
    serializer_class = MixedSerializer


# endregion


# region Fixtures


@pytest.fixture
def snapshot_attrs(snapshot) -> AmberSnapshotExtension:
    return snapshot.use_extension(AmberAttrsExtension)


@pytest.fixture
def snapshot_pydantic(snapshot) -> AmberSnapshotExtension:
    return snapshot.use_extension(AmberPydanticExtension)


@pytest.fixture
def snapshot_mixed(snapshot) -> AmberSnapshotExtension:
    return snapshot.use_extension(AmberMixedExtension)


# endregion


# region Tests
def test_attrs_plugin(snapshot_attrs):
    """Test serialization of an attrs class using the AmberAttrsExtension."""
    point = AttrsPoint(x=1, y=2)
    assert point == snapshot_attrs


def test_pydantic_plugin(snapshot_pydantic):
    """Test serialization of a Pydantic model using the AmberPydanticExtension."""
    point = PydanticPoint(x=1, y=2)
    assert point == snapshot_pydantic


def test_mixed_plugins(snapshot_mixed):
    """Test serialization of mixed data types using the AmberMixedExtension."""
    complex_data = {
        "attrs": AttrsPoint(x=1, y=2),
        "dataclass": DataclassPoint(x=3, y=4),
        "pydantic": PydanticPoint(x=5, y=6),
        "list_mixed": [
            AttrsPoint(x=10, y=20),
            DataclassPoint(x=30, y=40),
        ],
    }
    assert complex_data == snapshot_mixed


def test_nested_structures(snapshot_mixed):
    """Test serialization of nested structures using the AmberMixedExtension."""
    data = Outer(middle=Middle(inner=Inner(val=42), other="nested"), tags=["c"])
    assert data == snapshot_mixed


def test_complex_pydantic_model(snapshot_pydantic):
    """Test serialization of a complex Pydantic model using the AmberPydanticExtension.

    Ensures nested models, lists, and dicts are handled correctly.
    Ensures field ordering is preserved as defined in the model.
    """
    data = ComplexModel(
        end=PydanticPoint(x=10, y=10),
        mapping={"first": Inner(val=100), "second": Inner(val=200)},
        start=PydanticPoint(x=0, y=0),
        values=[Inner(val=1), Inner(val=2)],
    )
    assert data == snapshot_pydantic


def test_numpy_ndarray_auto(snapshot):
    """NumPy ndarrays soft-auto-enable on the default Amber serializer."""
    assert np.array([[1, 2], [3, 4]], dtype=np.int64) == snapshot


def test_numpy_scalar_auto(snapshot):
    """NumPy scalars soft-auto-enable on the default Amber serializer."""
    assert np.float64(1.5) == snapshot


def test_pandas_dataframe_auto(snapshot):
    """pandas DataFrames soft-auto-enable on the default Amber serializer."""
    # Column order intentionally not alphabetical to assert stability.
    df = pd.DataFrame(
        {"b": [2, 1], "a": [1.5, 2.5]},
        index=["y", "x"],
    ).astype({"b": "int64", "a": "float64"})
    assert df == snapshot


def test_pandas_series_auto(snapshot):
    """pandas Series soft-auto-enable on the default Amber serializer."""
    series = pd.Series([1, 2], name="counts", index=["a", "b"], dtype="int64")
    assert series == snapshot


def test_nested_numpy_pandas(snapshot):
    """Nested NumPy/pandas values serialize via soft-auto plugins."""
    data = {
        "arr": np.array([1, 2], dtype=np.int64),
        "df": pd.DataFrame({"x": [1], "y": [2.5]}).astype(
            {"x": "int64", "y": "float64"}
        ),
        "nested": {
            "series": pd.Series([3.0], name="s", dtype="float64"),
            "scalar": np.int64(9),
        },
    }
    assert data == snapshot


def test_optional_plugins_skip_missing_dependencies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_import = optional_plugins.import_module

    def fake_import(name: str, package: str | None = None):
        if name.endswith(("numpy_plugin", "pandas_plugin")):
            raise ImportError(f"{name} is unavailable")
        return real_import(name, package)

    optional_plugins.get_optional_amber_serializer_plugins.cache_clear()
    monkeypatch.setattr(optional_plugins, "import_module", fake_import)
    try:
        assert optional_plugins.get_optional_amber_serializer_plugins() == ()
        assert "ndarray" not in AmberDataSerializer.serialize(
            np.array([1], dtype=np.int64)
        )
    finally:
        optional_plugins.get_optional_amber_serializer_plugins.cache_clear()


def test_explicit_numpy_plugin_is_not_duplicated() -> None:
    # NumpyPlugin cannot serialize a dict, so plugin iteration continues
    # onto the soft-auto NumpyPlugin and must skip the duplicate.
    serialized = NumpySerializer.serialize({"n": 1})
    assert serialized.startswith("dict(")
    assert NumpySerializer.serialize(np.array([1, 2], dtype=np.int64)).startswith(
        "ndarray("
    )


def test_masked_array_is_not_serialized_as_ndarray() -> None:
    data = np.ma.array([1, 2], mask=[False, True])
    assert not NumpyPlugin.is_data_serializable(data)


def test_numpy_value_getter_rejects_unknown_property() -> None:
    with pytest.raises(KeyError, match="missing"):
        _numpy_value_getter(np.array([1], dtype=np.int64), "missing")


def test_pandas_value_getter_rejects_unknown_property_and_type() -> None:
    frame = pd.DataFrame({"a": [1]})
    series = pd.Series([1], dtype="int64")

    with pytest.raises(KeyError, match="missing"):
        _pandas_value_getter(frame, "missing")
    with pytest.raises(KeyError, match="missing"):
        _pandas_value_getter(series, "missing")
    with pytest.raises(TypeError, match="Unsupported pandas type"):
        _pandas_value_getter(["not", "pandas"], "data")
    assert not PandasPlugin.is_data_serializable(frame.index)


# endregion
