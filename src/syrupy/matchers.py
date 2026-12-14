import builtins
import math
import re
from collections.abc import Callable
from decimal import Decimal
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
    kwargs["replacer"] = lambda data, path_matches: (
        replacer(
            data,
            _path_match(str(data), value_patterns[path_matches.re.pattern], regex),
        )
        if path_matches.re.pattern in value_patterns
        else data
    )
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

    Parameter names match ``pytest.approx`` (``rel`` / ``abs``). NaN and
    infinity values are left unchanged. When neither ``ndigits``, ``rel``,
    nor ``abs`` is given, values are rounded to 5 decimal places. Float
    inputs stay ``float``; Decimal inputs stay ``Decimal``.
    """
    if ndigits is not None and (rel is not None or abs is not None):
        raise ValueError(gettext("Cannot specify ndigits together with rel or abs"))

    abs_tol = abs

    def replacer(data: "SerializableData", _: "MatchResult") -> "SerializableData":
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

    return path_type(types=(float, Decimal), replacer=replacer)


def _round_float_or_decimal(
    data: float | Decimal,
    *,
    ndigits: int | None,
    rel: float | None,
    abs_tol: float | None,
) -> float | Decimal:
    digits = 5 if ndigits is None and rel is None and abs_tol is None else ndigits

    if isinstance(data, Decimal):
        if digits is not None:
            return round(data, digits)
        tol_dec = max(
            Decimal(str(abs_tol or 0)),
            Decimal(str(rel or 0)) * builtins.abs(data),
        )
        if tol_dec == 0:
            return data
        return round(data / tol_dec) * tol_dec

    if digits is not None:
        return round(data, digits)
    tol_float = max(abs_tol or 0.0, (rel or 0.0) * builtins.abs(data))
    if tol_float == 0:
        return data
    return round(data / tol_float) * tol_float
