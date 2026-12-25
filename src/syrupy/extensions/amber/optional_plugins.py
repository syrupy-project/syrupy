"""Optional Amber serializer plugins loaded when their dependencies are installed."""

from __future__ import annotations

from functools import lru_cache
from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from syrupy.extensions.amber.serializer import AmberDataSerializerPlugin

# Optional plugins loaded when auto_serializer_plugins is True and imports succeed.
_OPTIONAL_AMBER_SERIALIZER_PLUGIN_PATHS: tuple[str, ...] = (
    "syrupy.extensions.amber.numpy_plugin.NumpyPlugin",
    "syrupy.extensions.amber.pandas_plugin.PandasPlugin",
    "syrupy.extensions.amber.attrs_plugin.AttrsPlugin",
    "syrupy.extensions.amber.pydantic_plugin.PydanticPlugin",
)


@lru_cache(maxsize=1)
def get_optional_amber_serializer_plugins() -> tuple[
    type[AmberDataSerializerPlugin], ...
]:
    """Import optional Amber plugins, skipping any whose dependencies are missing."""
    plugins: list[type[AmberDataSerializerPlugin]] = []
    for dotted_path in _OPTIONAL_AMBER_SERIALIZER_PLUGIN_PATHS:
        module_path, class_name = dotted_path.rsplit(".", 1)
        try:
            module = import_module(module_path)
        except ImportError:
            continue
        plugins.append(getattr(module, class_name))
    return tuple(plugins)
