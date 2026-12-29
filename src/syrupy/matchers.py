import builtins
import math
import re
from collections.abc import Callable
from decimal import Decimal, getcontext, localcontext
from gettext import gettext
from typing import (
    TYPE_CHECKING,
    Any,
)

from syrupy.extensions.amber.serializer import (
    AmberDataSerializer,
    Repr,
)

if TYPE_CHECKING:
    from syrupy.types import (
        PropertyMatcher,
        PropertyPath,
        PropertyValueType,
        SerializableData,
    )

    try:
        MatchResult = re.Match[str] | None
    except TypeError:
        globals()["MatchResult"] = re.Match | None
    Replacer = Callable[[SerializableData, MatchResult], SerializableData]


class PathTypeError(TypeError):
    pass


class StrictPathTypeError(PathTypeError):
    pass


def path_type(
    mapping: dict[str, tuple["PropertyValueType", ...]] | None = None,
    *,
    types: tuple["PropertyValueType", ...] = (),
    strict: bool = True,
    regex: bool = False,
    replacer: "Replacer" = lambda data, _: Repr(AmberDataSerializer.object_type(data)),
) -> "PropertyMatcher":
    """
    Factory to create a matcher using path and type mapping.
    Usecase:
    Replacing all values of certain types at specified paths.
    with their class name instead. Allows for deterministic
    snapshots on non-deterministic class e.g. datetime, random etc.
    """
    if not mapping and not types:
        raise PathTypeError(gettext("Both mapping and types argument cannot be empty"))

    def path_type_matcher(
        *, data: "SerializableData", path: "PropertyPath"
    ) -> "SerializableData | None":
        path_str = ".".join(str(p) for p, _ in path)
        if mapping:
            for pattern in mapping:
                matches = _path_match(path_str, pattern, regex)
                if matches:
                    for type_to_match in mapping[pattern]:
                        if isinstance(data, type_to_match):
                            return replacer(data, matches)
                    if strict:
                        raise StrictPathTypeError(
                            gettext(
                                "{} at '{}' of type {} does not "
                                "match any of the expected types: {}"
                            ).format(data, path_str, data.__class__, mapping[pattern])
                        )
        for type_to_match in types:
            if isinstance(data, type_to_match):
                return replacer(data, None)
        return data

    return path_type_matcher


def path_value(
    mapping: dict[str, str],
    *,
    types: tuple["PropertyValueType", ...],
    replacer: "Replacer",
    **kwargs: Any,
) -> "PropertyMatcher":
    """
    Matches the path regex against the string repr of values for the types specified
    """

    regex = kwargs.get("regex", False)
    # path_type matches the path with _path_match, which escapes the key when
    # regex is off, so the Match handed back carries the escaped pattern. Key
    # the value lookup by that same form, or a path key with a regex-special
    # char (e.g. the "." joining a nested path) never matches and the value is
    # silently left unreplaced.
    value_patterns = {(k if regex else re.escape(k)): v for k, v in mapping.items()}
    kwargs["mapping"] = dict.fromkeys(mapping, types)

    def replace_when_value_matches(
        data: "SerializableData", path_matches: "MatchResult"
    ) -> "SerializableData":
        # path_type always passes the path Match for mapping hits.
        assert path_matches is not None
        value_pattern = value_patterns.get(path_matches.re.pattern)
        value_match = (
            None
            if value_pattern is None
            else _path_match(str(data), value_pattern, regex)
        )
        if value_match is None:
            return data
        return replacer(data, value_match)

    kwargs["replacer"] = replace_when_value_matches
    return path_type(**kwargs)


def _path_match(path: str, pattern: str, is_regex: bool) -> "MatchResult":
    """Match path against regular string or regex pattern"""
    if not is_regex:
        pattern = re.escape(pattern)
    return re.fullmatch(pattern, path)


def compose_matchers(*matchers: "PropertyMatcher") -> "PropertyMatcher":
    """
    Composes 1 or more matchers into a single matcher.
    """

    def _matcher(
        *, data: "SerializableData", path: "PropertyPath"
    ) -> "SerializableData | None":
        for matcher in matchers:
            try:
                data = matcher(data=data, path=path)
            except StrictPathTypeError:
                # ignore strict mode when composing matchers
                pass

        return data

    return _matcher


def round_floats(
    *,
    ndigits: int | None = None,
    rel: float | None = None,
    abs: float | None = None,  # noqa: A002
) -> "PropertyMatcher":
    """
    Round float and Decimal values before serialization for more stable
    snapshots.

    Parameter names match ``pytest.approx`` (``rel`` / ``abs``). This
    matcher quantizes values onto a grid; it does not perform
    ``pytest.approx``-style equality. NaN and infinity values are left
    unchanged. When neither ``ndigits``, ``rel``, nor ``abs`` is given,
    values are rounded to 5 decimal places. Float inputs stay ``float``;
    Decimal inputs stay ``Decimal``.
    """
    if ndigits is not None and (rel is not None or abs is not None):
        raise ValueError(gettext("Cannot specify ndigits together with rel or abs"))
    if rel is not None and not math.isfinite(rel):
        raise ValueError(gettext("rel must be finite"))
    if abs is not None and not math.isfinite(abs):
        raise ValueError(gettext("abs must be finite"))
    if rel is not None and rel < 0:
        raise ValueError(gettext("rel must be >= 0"))
    if abs is not None and abs < 0:
        raise ValueError(gettext("abs must be >= 0"))

    abs_tol = abs

    def matcher(
        *, data: "SerializableData", path: "PropertyPath"
    ) -> "SerializableData":
        if isinstance(data, float):
            if math.isnan(data) or math.isinf(data):
                return data
            return _round_float_or_decimal(
                data, ndigits=ndigits, rel=rel, abs_tol=abs_tol
            )

        if isinstance(data, Decimal):
            if data.is_nan() or data.is_infinite():
                return data
            return _round_float_or_decimal(
                data, ndigits=ndigits, rel=rel, abs_tol=abs_tol
            )

        return data

    return matcher


def _round_float_or_decimal(
    data: float | Decimal,
    *,
    ndigits: int | None,
    rel: float | None,
    abs_tol: float | None,
) -> float | Decimal:
    digits = 5 if ndigits is None and rel is None and abs_tol is None else ndigits

    if digits is not None:
        if isinstance(data, Decimal):
            return _round_decimal(data, digits)
        return round(data, digits)

    if isinstance(data, Decimal):
        return _snap_decimal_to_tolerances(data, rel=rel, abs_tol=abs_tol)

    tol_float = max(abs_tol or 0.0, (rel or 0.0) * builtins.abs(data))
    if tol_float == 0:
        return data
    # Snap in Decimal space so binary artifacts such as
    # ``round(0.3 / 0.1) * 0.1 == 0.30000000000000004`` do not leak into snapshots.
    return float(_snap_decimal(Decimal(str(data)), Decimal(str(tol_float))))


def _round_decimal(data: Decimal, ndigits: int) -> Decimal:
    # round() needs enough precision for the value's magnitude, the requested
    # scale, and a carry digit. The default context precision of 28 is too
    # small for large Decimals, and a reduced caller precision can fail even
    # for ordinary values. A wider local context keeps the same canonical form
    # as round() on smaller Decimals, including trailing zeros.
    precision = max(1, getcontext().prec, data.adjusted() + abs(ndigits) + 2)
    with localcontext(prec=precision):
        return round(data, ndigits)


def _decimal_grid_precision(data: Decimal, rel_dec: Decimal, abs_dec: Decimal) -> int:
    extra = max(
        len(rel_dec.as_tuple().digits),
        len(abs_dec.as_tuple().digits),
        1,
    )
    magnitude = max(data.adjusted() + 1, 1)
    return max(
        1,
        getcontext().prec,
        len(data.as_tuple().digits) + extra + 4,
        magnitude + extra + 4,
    )


def _snap_decimal_to_tolerances(
    data: Decimal,
    *,
    rel: float | None,
    abs_tol: float | None,
) -> Decimal:
    abs_dec = Decimal(str(abs_tol or 0))
    rel_dec = Decimal(str(rel or 0))
    # rel * abs(data) and the subsequent snap both use the decimal context.
    # Large Decimals need more than the default precision or the grid drifts.
    with localcontext(prec=_decimal_grid_precision(data, rel_dec, abs_dec)):
        tol_dec = max(abs_dec, rel_dec * builtins.abs(data))
        if tol_dec == 0:
            return data
        return _snap_decimal(data, tol_dec)


def _snap_decimal(data: Decimal, increment: Decimal) -> Decimal:
    precision = max(
        1,
        getcontext().prec,
        len(data.as_tuple().digits) + len(increment.as_tuple().digits) + 4,
        max(data.adjusted() + 1, 1) + len(increment.as_tuple().digits) + 4,
    )
    with localcontext(prec=precision):
        return round(data / increment) * increment
