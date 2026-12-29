import datetime
import uuid
from decimal import Decimal, getcontext, localcontext

import numpy as np
import pandas as pd
import pytest

from syrupy.extensions.amber import AmberSnapshotExtension
from syrupy.extensions.amber.numpy_plugin import NumpyPlugin
from syrupy.extensions.amber.pandas_plugin import PandasPlugin
from syrupy.extensions.amber.serializer import (
    AmberDataSerializer,
    Repr,
)
from syrupy.matchers import (
    PathTypeError,
    compose_matchers,
    path_type,
    path_value,
    round_floats,
)


def test_matcher_path_type_noop(snapshot):
    with pytest.raises(PathTypeError, match="argument cannot be empty"):
        path_type()


def test_matches_expected_type(snapshot):
    my_matcher = path_type(
        {"date_created": (datetime.datetime,), "nested.id": (int,)}, types=(uuid.UUID,)
    )
    actual = {
        "date_created": datetime.datetime.now(),
        "nested": {"id": 4},
        "nested_id": 5,
        "some_uuid": uuid.uuid4(),
    }
    assert actual == snapshot(matcher=my_matcher)


def test_raises_unexpected_type(snapshot):
    kwargs = {
        "mapping": {
            "date_created": (datetime.datetime,),
            "date_updated": (datetime.datetime,),
            "nested.id": (str,),
        },
        "types": (uuid.UUID, int),
    }
    actual = {
        "date_created": datetime.datetime.now(),
        "date_updated": datetime.date(2020, 6, 1),
        "nested": {"id": 4},
        "some_uuid": uuid.uuid4(),
    }
    assert actual == snapshot(matcher=path_type(**kwargs, strict=False))
    with pytest.raises(AssertionError, match="does not match any of the expected"):
        assert actual == snapshot(matcher=path_type(**kwargs))


def test_matches_non_deterministic_snapshots(snapshot):
    def matcher(data, path):
        if isinstance(data, uuid.UUID):
            return Repr("UUID(...)")
        if isinstance(data, datetime.datetime):
            return Repr("datetime.datetime(...)")
        if tuple(p for p, _ in path[-2:]) == ("c", 0):
            return "Your wish is my command"
        return data

    assert {
        "a": uuid.uuid4(),
        "b": {"b_1": "This is deterministic", "b_2": datetime.datetime.now()},
        "c": ["Replace this one", "Do not replace this one"],
    } == snapshot(matcher=matcher)
    assert {
        "a": uuid.UUID("06335e84-2872-4914-8c5d-3ed07d2a2f16"),
        "b": {
            "b_1": "This is deterministic",
            "b_2": datetime.datetime(year=2020, month=5, day=31),
        },
        "c": ["Replace this one", "Do not replace this one"],
    } == snapshot


def test_matches_regex_in_regex_mode(snapshot):
    my_matcher = path_type(
        {
            r"data\.list\..*\.date_created": (datetime.datetime,),
            r"any_number": (int,),
            "any_number.adjacent": (str,),
        },
        regex=True,
    )
    actual = {
        "data": {
            "list": [
                {"k": "1", "date_created": datetime.datetime.now()},
                {"k": "2", "date_created": datetime.datetime.now()},
            ],
        },
        "any_number": 3,
        "any_number_adjacent": "hi",
        "specific_number": 5,
    }
    assert actual == snapshot(matcher=my_matcher)


def test_regex_matcher_str_value(request, snapshot, tmp_path):
    def replacer(data, match):
        # check that the match is for the expected file path
        if match and request.node.name in match[0]:
            return match[0].replace(match[1], "<tmp-path>/")
        return Repr(AmberDataSerializer.object_type(data))

    my_matcher = path_value(
        {
            r"data\.list\..*\.id": "[a-z0-9]{8}-([a-z0-9]{4}-){3}[a-z0-9]{12}",
            "dir": rf"(.*){request.node.name}.*",
        },
        types=(str, uuid.UUID),
        replacer=replacer,
        regex=True,
    )
    actual = {
        "data": {
            "any_number": 3,
            "any_string": "hello",
            "list": [
                {"k": "1", "id": uuid.uuid4()},
                {"k": "2", "id": uuid.uuid4()},
            ],
        },
        "dir": str(tmp_path),
    }
    assert actual == snapshot(matcher=my_matcher)


def test_path_value_replaces_nested_value_in_literal_mode():
    # regex=False (the default) must still replace values at nested paths, whose
    # keys contain the "." path separator. The escaped path pattern used to miss
    # the value lookup, silently leaving the value unreplaced in the snapshot.
    def replacer(data, match):
        return "REDACTED" if match else data

    matcher = path_value(
        {"user.token": "abc12345"},
        types=(str,),
        replacer=replacer,
    )

    serialized = AmberDataSerializer.serialize(
        {"user": {"token": "abc12345"}}, matcher=matcher
    )

    assert "REDACTED" in serialized
    assert "abc12345" not in serialized


def test_path_value_only_calls_replacer_when_value_matches():
    calls: list[str] = []

    def replacer(data, match):
        calls.append(str(data))
        return match[0].replace(match[1], "<tmp-file-path>/")

    matcher = path_value(
        mapping={"file_path": r"\w+://(.*/)+dir/filename.txt"},
        replacer=replacer,
        types=(str,),
        regex=True,
    )
    path = (("file_path", str),)

    assert (
        matcher(data="scheme://tmp/123/dir/filename.txt", path=path)
        == "scheme://<tmp-file-path>/dir/filename.txt"
    )
    assert matcher(data="other.txt", path=path) == "other.txt"
    assert calls == ["scheme://tmp/123/dir/filename.txt"]


def test_path_value_literal_mode_leaves_non_matching_values_unchanged():
    calls: list[str] = []

    def replacer(data, match):
        calls.append(str(data))
        return "REDACTED"

    matcher = path_value(
        {"user.token": "abc12345"},
        types=(str,),
        replacer=replacer,
    )
    path = (("user", dict), ("token", str))

    assert matcher(data="abc12345", path=path) == "REDACTED"
    assert matcher(data="public", path=path) == "public"
    assert calls == ["abc12345"]


def test_compose_matchers_continues_after_strict_path_type_mismatch():
    matcher = compose_matchers(
        path_type({"id": (str,)}, strict=True),
        path_type(types=(int,), replacer=lambda *_: "INT"),
    )

    assert matcher(data=4, path=(("id", int),)) == "INT"


def test_multiple_matchers(snapshot):
    data = {"number": 1, "datetime": datetime.datetime.now(), "float": 1.3}

    assert data == snapshot(
        matcher=compose_matchers(
            path_type(types=(list,), replacer=lambda *_: "DO_NOT_MATCH"),
            path_type(types=(int, float), replacer=lambda *_: "MATCHER_1"),
            path_type(types=(datetime.datetime,), replacer=lambda *_: "MATCHER_2"),
        ),
    )


def test_round_floats_ndigits(snapshot):
    assert (2.0 / 3.0) == snapshot(matcher=round_floats(ndigits=5))


def test_round_floats_default_ndigits(snapshot):
    assert 1.23456789 == snapshot(matcher=round_floats())


def test_round_floats_rel_abs_grid(snapshot):
    # tol = max(0.1, 0.05 * 1.29) = 0.1 → snaps 1.29 to 1.3
    assert 1.29 == snapshot(matcher=round_floats(rel=0.05, abs=0.1))


def test_round_floats_nested_dict(snapshot):
    assert {
        "a": 1.23456789,
        "nested": {"b": 2.0 / 3.0, "c": [9.87654321, 0.1 + 0.2]},
    } == snapshot(matcher=round_floats(ndigits=4))


def test_round_floats_nan_inf_unchanged():
    matcher = round_floats(ndigits=2)
    for value in (float("nan"), float("inf"), float("-inf")):
        assert matcher(data=value, path=()) is value


def test_round_floats_rejects_conflicting_args():
    with pytest.raises(ValueError, match="ndigits together with rel or abs"):
        round_floats(ndigits=2, rel=1e-3)
    with pytest.raises(ValueError, match="ndigits together with rel or abs"):
        round_floats(ndigits=2, abs=1e-3)
    with pytest.raises(ValueError, match="ndigits together with rel or abs"):
        round_floats(ndigits=2, rel=1e-3, abs=1e-3)


def test_round_floats_rejects_negative_tolerances():
    with pytest.raises(ValueError, match="rel must be >= 0"):
        round_floats(rel=-1e-3)
    with pytest.raises(ValueError, match="abs must be >= 0"):
        round_floats(abs=-1e-3)


@pytest.mark.parametrize("tolerance", [float("inf"), float("-inf"), float("nan")])
def test_round_floats_rejects_non_finite_tolerances(tolerance):
    # A non-finite grid increment cannot snap values: inf/nan abs raised a
    # decimal.InvalidOperation (or a cryptic ValueError) from inside the
    # matcher, and nan rel silently left values unrounded.
    with pytest.raises(ValueError, match="rel must be finite"):
        round_floats(rel=tolerance)
    with pytest.raises(ValueError, match="abs must be finite"):
        round_floats(abs=tolerance)


def test_round_floats_leaves_non_floats():
    matcher = round_floats(ndigits=2)
    assert matcher(data=42, path=()) == 42
    assert matcher(data="1.23", path=()) == "1.23"


def test_round_floats_zero_tol_skips_rounding():
    matcher = round_floats(rel=0.0, abs=0.0)
    value = 1.23456789
    assert matcher(data=value, path=()) == value


def test_round_floats_rel_only_and_abs_only():
    # Only rel is given, so abs is treated as 0. tol = 0.3 * 1.0 = 0.3 → 0.9
    rel_matcher = round_floats(rel=0.3)
    assert rel_matcher(data=1.0, path=()) == 0.9
    assert rel_matcher(data=Decimal("1.0"), path=()) == Decimal("0.9")

    abs_matcher = round_floats(abs=0.1)
    assert abs_matcher(data=1.29, path=()) == 1.3
    # Grid snapping must not leak binary artifacts into the serialized float.
    assert abs_matcher(data=0.3, path=()) == 0.3
    assert repr(abs_matcher(data=0.3, path=())) == "0.3"
    assert abs_matcher(data=-1.29, path=()) == -1.3


def test_round_floats_serialize_with_grid():
    serialized = AmberDataSerializer.serialize(
        {"x": 1.29, "y": float("nan")},
        matcher=round_floats(rel=0.05, abs=0.1),
    )
    assert "1.3" in serialized
    assert "nan" in serialized


def test_round_floats_decimal_ndigits(snapshot):
    assert Decimal("1.23456789") == snapshot(matcher=round_floats(ndigits=4))


def test_round_floats_decimal_rel_abs(snapshot):
    # tol = max(0.1, 0.05 * 1.29) = 0.1 → snaps 1.29 to 1.3
    assert Decimal("1.29") == snapshot(matcher=round_floats(rel=0.05, abs=0.1))


def test_round_floats_decimal_default_ndigits(snapshot):
    assert Decimal("1.23456789") == snapshot(matcher=round_floats())


def test_round_floats_decimal_nan_inf_unchanged():
    matcher = round_floats(ndigits=2)
    for value in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
        assert matcher(data=value, path=()) is value


def test_round_floats_decimal_zero_tol_skips_rounding():
    matcher = round_floats(rel=0.0, abs=0.0)
    value = Decimal("1.23456789")
    assert matcher(data=value, path=()) == value


def test_round_floats_preserves_numeric_types():
    matcher = round_floats(ndigits=2)
    rounded_float = matcher(data=1.234, path=())
    rounded_decimal = matcher(data=Decimal("1.234"), path=())
    assert isinstance(rounded_float, float)
    assert isinstance(rounded_decimal, Decimal)
    assert rounded_float == 1.23
    assert rounded_decimal == Decimal("1.23")


def test_round_floats_mixed_float_and_decimal(snapshot):
    assert {
        "f": 1.23456789,
        "d": Decimal("9.87654321"),
    } == snapshot(matcher=round_floats(ndigits=3))


class NumpyPandasSerializer(AmberDataSerializer):
    serializer_plugins = [NumpyPlugin, PandasPlugin]


class AmberNumpyPandasExtension(AmberSnapshotExtension):
    serializer_class = NumpyPandasSerializer


def test_round_floats_numpy_and_pandas(snapshot):
    snapshot = snapshot.use_extension(AmberNumpyPandasExtension)
    matcher = round_floats(ndigits=3)
    assert np.array([1.23456789, 2.0 / 3.0]) == snapshot(matcher=matcher)
    assert pd.Series([1.23456789, 0.1 + 0.2]) == snapshot(matcher=matcher)


@pytest.mark.parametrize(
    "value, expected",
    [
        # 24 integer digits + 5 decimal places exceed the default precision of 28.
        ("123456789012345678901234.1234567", "123456789012345678901234.12346"),
        ("-123456789012345678901234.1234567", "-123456789012345678901234.12346"),
        ("999999999999999999999999.9999999", "1000000000000000000000000.00000"),
        # Canonical round() form pads to ndigits, matching smaller Decimals.
        ("123456789012345678901234567.25", "123456789012345678901234567.25000"),
        ("1E+40", "10000000000000000000000000000000000000000.00000"),
        ("1.2", "1.20000"),
    ],
)
def test_round_floats_decimal_beyond_context_precision(value, expected):
    result = round_floats()(data=Decimal(value), path=())
    assert str(result) == expected
    assert AmberDataSerializer.serialize(result) == f"Decimal('{expected}')"


def test_round_floats_decimal_negative_ndigits_beyond_context_precision():
    value = Decimal(123456789012345678901234567890)
    result = round_floats(ndigits=-2)(data=value, path=())
    with localcontext(prec=80):
        expected = round(value, -2)
    assert result == expected
    assert repr(result) == repr(expected)


def test_round_floats_decimal_ndigits_with_reduced_context_precision():
    context = getcontext()
    previous_prec = context.prec
    context.prec = 6
    try:
        result = round_floats()(data=Decimal("12.3"), path=())
    finally:
        context.prec = previous_prec
    assert str(result) == "12.30000"


@pytest.mark.parametrize(
    "kwargs, value, expected",
    [
        # Default precision rounds this 29-digit Decimal to 1E+28.
        (
            {"abs": 1e-3},
            "9999999999999999999999999999.9",
            "9999999999999999999999999999.900",
        ),
        (
            {"abs": 1e-3},
            "-9999999999999999999999999999.9",
            "-9999999999999999999999999999.900",
        ),
        (
            {"rel": 1e-3},
            "9999999999999999999999999999.9",
            "9999999999999999999999999999.9000",
        ),
        (
            {"rel": 1e-3, "abs": 1e-3},
            "9999999999999999999999999999.9",
            "9999999999999999999999999999.9000",
        ),
        (
            {"abs": 1e-3},
            "1E+40",
            "10000000000000000000000000000000000000000.000",
        ),
    ],
)
def test_round_floats_decimal_rel_abs_beyond_context_precision(kwargs, value, expected):
    result = round_floats(**kwargs)(data=Decimal(value), path=())
    assert str(result) == expected
    with localcontext(prec=80):
        abs_dec = Decimal(str(kwargs.get("abs") or 0))
        rel_dec = Decimal(str(kwargs.get("rel") or 0))
        data = Decimal(value)
        tol = max(abs_dec, rel_dec * abs(data))
        reference = round(data / tol) * tol
    assert result == reference
