import datetime
import inspect
import json
from collections import OrderedDict
from collections.abc import Iterable, Iterator
from pathlib import PurePath
from types import (
    FunctionType,
    MappingProxyType,
)
from typing import (
    TYPE_CHECKING,
    Any,
)

from syrupy.constants import SYMBOL_ELLIPSIS
from syrupy.extensions.amber.serializer import Repr
from syrupy.extensions.single_file import (
    SingleFileSnapshotExtension,
    WriteMode,
)

if TYPE_CHECKING:
    from syrupy.types import (
        PropertyFilter,
        PropertyMatcher,
        PropertyPath,
        SerializableData,
        SerializedData,
    )


class JSONSnapshotExtension(SingleFileSnapshotExtension):
    _max_depth: int = 99
    _write_mode = WriteMode.TEXT
    file_extension = "json"

    @classmethod
    def sort(cls, iterable: Iterable[Any]) -> Iterable[Any]:
        # Homogeneous strings or numbers already have a total order, which is
        # the common path for dict keys, namedtuple fields, and ordinary sets.
        values = list(iterable)
        if cls.__has_natural_total_order(values):
            return sorted(values)

        # Pre-sort by a deterministic form so a natural ordering that is only
        # partial keeps a deterministic order for incomparable elements. E.g.
        # frozensets order by the subset relation, so two distinct frozensets
        # where neither is a subset of the other compare as neither < nor >;
        # a plain sorted() would then leave them in hash-seeded set iteration
        # order. Apply the natural order only when < is a total order:
        # sorted() is otherwise version-dependent. Values with no natural
        # order (e.g. mixed int/str) keep the pre-sorted order instead of
        # tying on str() as {1, "1"} previously did.
        values.sort(key=cls._sort_key)
        if cls.__lt_defines_total_order(values):
            return sorted(values)
        return values

    @staticmethod
    def __has_natural_total_order(values: list[Any]) -> bool:
        if not values:
            return True
        first = values[0]
        if isinstance(first, str):
            return all(isinstance(value, str) for value in values)
        if isinstance(first, (int, float)):
            return all(isinstance(value, (int, float)) for value in values)
        return False

    @staticmethod
    def __lt_defines_total_order(values: list[Any]) -> bool:
        for index, left in enumerate(values):
            for right in values[index + 1 :]:
                try:
                    less = left < right
                    greater = right < left
                except TypeError:
                    return False
                if not less and not greater and left != right:
                    return False
        return True

    @classmethod
    def _sort_key(
        cls, value: Any, seen: frozenset[int] = frozenset()
    ) -> tuple[str, str]:
        # The str form preserves the ordering of the previous key=str
        # fallback; the repr form breaks ties it left to input order.
        repr_form = cls._sort_form(value, use_repr=True, seen=seen)
        if cls.__sort_str_matches_repr(value):
            return (repr_form, repr_form)
        return (cls._sort_form(value, use_repr=False, seen=seen), repr_form)

    @staticmethod
    def __sort_str_matches_repr(value: Any) -> bool:
        # These forms are identical for str() and repr(), so the slow path
        # only needs to render them once.
        if value is None or isinstance(
            value,
            (
                int,
                float,
                bytes,
                tuple,
                frozenset,
                set,
                list,
                dict,
                Iterator,
                FunctionType,
            ),
        ):
            return True
        return value.__class__.__repr__ is object.__repr__

    @classmethod
    def _sort_form(
        cls,
        value: Any,
        *,
        use_repr: bool,
        seen: frozenset[int] = frozenset(),
    ) -> str:
        """Deterministic str()/repr()-like form of ``value`` for sorting.

        Unlike str()/repr(), container members are ordered deterministically
        rather than by hash-seeded set/dict iteration order, and iterators
        are described without being consumed.
        """
        if isinstance(value, Iterator):
            return f"<{value.__class__.__qualname__}>"
        if isinstance(value, (dict, set, frozenset, list, tuple)):
            if id(value) in seen:
                return "..."
            seen = seen | {id(value)}

            def form(item: Any) -> str:
                # str() of a container reprs its members, so members always
                # use the repr form regardless of the outer form.
                return cls._sort_form(item, use_repr=True, seen=seen)

            if isinstance(value, dict):
                items = sorted(
                    value.items(),
                    key=lambda item: (
                        cls._sort_key(item[0], seen),
                        cls._sort_key(item[1], seen),
                    ),
                )
                entries = ", ".join(
                    f"{cls._sort_form(key, use_repr=True, seen=seen)}: {form(item)}"
                    for key, item in items
                )
                return "{" + entries + "}"
            if isinstance(value, (set, frozenset)):
                entries = ", ".join(
                    form(item)
                    for item in sorted(
                        value, key=lambda item: cls._sort_key(item, seen)
                    )
                )
                if isinstance(value, frozenset):
                    return f"frozenset({{{entries}}})" if entries else "frozenset()"
                return "{" + entries + "}" if entries else "set()"
            if cls.__is_namedtuple(value):
                fields: tuple[str, ...] = getattr(value, "_fields", ())
                entries = ", ".join(
                    f"{field}={form(getattr(value, field))}" for field in fields
                )
                return f"{value.__class__.__name__}({entries})"
            entries = ", ".join(form(item) for item in value)
            if isinstance(value, list):
                return f"[{entries}]"
            if len(value) == 1:
                entries += ","
            return f"({entries})"
        if isinstance(value, FunctionType):
            return (
                f"<{FunctionType.__name__} "
                f"{value.__qualname__}{inspect.signature(value)!s}>"
            )
        if value.__class__.__repr__ is object.__repr__:
            # The default repr embeds a memory address; _filter serializes
            # such values by class name, so sort them the same way. A custom
            # __str__ still distinguishes instances where one is defined.
            if value.__class__.__str__ is not object.__str__:
                return str(value)
            return f"<class '{value.__class__.__name__}'>"
        return repr(value) if use_repr else str(value)

    @classmethod
    def __is_namedtuple(cls, obj: Any) -> bool:
        return isinstance(obj, tuple) and all(
            isinstance(n, (str,)) for n in getattr(obj, "_fields", [None])
        )

    @staticmethod
    def _json_key(key: Any) -> str | None:
        """Return the JSON object key for a dict key, or None to skip it.

        JSON object keys are strings, so scalar keys are stringified the
        way ``json.dumps`` encodes them (``1`` -> ``"1"``,
        ``True`` -> ``"true"``, ``None`` -> ``"null"``) instead of being
        silently dropped. Key types JSON cannot represent (e.g. tuples
        and frozensets) keep being skipped.
        """
        if isinstance(key, str):
            return key
        if key is None or isinstance(key, (bool, int, float)):
            return json.dumps(key)
        return None

    @staticmethod
    def _is_filtered_out(
        key: Any,
        path: "PropertyPath",
        exclude: "PropertyFilter | None",
        include: "PropertyFilter | None",
    ) -> bool:
        if exclude and exclude(prop=key, path=path):
            return True
        return bool(include and not include(prop=key, path=path))

    @classmethod
    def _filter(
        cls,
        data: "SerializableData",
        *,
        depth: int = 0,
        path: "PropertyPath",
        exclude: "PropertyFilter | None" = None,
        include: "PropertyFilter | None" = None,
        matcher: "PropertyMatcher | None" = None,
        visited: set[Any] | None = None,
    ) -> "SerializableData":
        data_id = id(data)
        visited = set() if visited is None else visited
        if depth > cls._max_depth or data_id in visited:
            data = Repr(SYMBOL_ELLIPSIS)
        elif matcher:
            data = matcher(data=data, path=path)

        if isinstance(data, (int, float, str)) or data is None:
            return data

        if isinstance(data, PurePath):
            return data.as_posix()

        filtered_dct: dict[Any, Any]
        if isinstance(data, (dict, MappingProxyType)):
            filtered_dct = OrderedDict()
            keys = (
                cls.sort(data.keys())
                if not isinstance(data, (OrderedDict,))
                else data.keys()
            )
            for key in keys:
                value = data[key]
                if cls._is_filtered_out(key, path, exclude, include):
                    continue
                json_key = cls._json_key(key)
                if json_key is None:
                    continue
                if json_key in filtered_dct:
                    raise ValueError(
                        f"Duplicate JSON object key {json_key!r} after "
                        f"stringifying dict keys; key {key!r} collides "
                        "with an earlier key"
                    )
                filtered_dct[json_key] = cls._filter(
                    data=value,
                    depth=depth + 1,
                    path=(*path, (key, type(value))),
                    exclude=exclude,
                    include=include,
                    matcher=matcher,
                    visited={*visited, data_id},
                )
            return filtered_dct

        if cls.__is_namedtuple(data):
            filtered_dct = OrderedDict()
            for key in cls.sort(data._fields):
                if cls._is_filtered_out(key, path, exclude, include):
                    continue
                value = getattr(data, key)
                filtered_dct[key] = cls._filter(
                    data=value,
                    depth=depth + 1,
                    path=(*path, (key, type(value))),
                    exclude=exclude,
                    include=include,
                    matcher=matcher,
                    visited={*visited, data_id},
                )
            return filtered_dct

        if isinstance(data, (set, frozenset, list, tuple, Iterator)):
            filtered_lst: list[Any] = []
            iterable = (
                cls.sort(data) if isinstance(data, (set, frozenset)) else list(data)
            )
            for key, value in enumerate(iterable):
                if cls._is_filtered_out(key, path, exclude, include):
                    continue
                filtered_lst.append(
                    cls._filter(
                        data=value,
                        depth=depth + 1,
                        path=(*path, (key, type(value))),
                        exclude=exclude,
                        include=include,
                        matcher=matcher,
                        visited={*visited, data_id},
                    )
                )
            return filtered_lst

        if isinstance(data, (datetime.datetime,)):
            return data.strftime("%Y-%m-%dT%H:%M:%S.%f%z")

        if isinstance(data, (datetime.date,)):
            return data.strftime("%Y-%m-%d")

        if isinstance(data, FunctionType):
            return (
                f"<{FunctionType.__name__} "
                f"{data.__qualname__}{inspect.signature(data)!s}>"
            )

        if data.__class__.__repr__ != object.__repr__:
            return repr(data)

        return f"<class '{data.__class__.__name__}'>"

    def serialize(
        self,
        data: "SerializableData",
        *,
        exclude: "PropertyFilter | None" = None,
        include: "PropertyFilter | None" = None,
        matcher: "PropertyMatcher | None" = None,
    ) -> "SerializedData":
        data = self._filter(
            data=data,
            depth=0,
            path=(),
            exclude=exclude,
            include=include,
            matcher=matcher,
        )
        return json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
