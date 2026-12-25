import builtins
import importlib

from syrupy import types


def test_property_types_fall_back_without_mypy_extensions(monkeypatch) -> None:
    real_import = builtins.__import__

    def fake_import(name, globals_=None, locals_=None, fromlist=(), level=0):
        if name == "mypy_extensions":
            raise ImportError("mypy_extensions is unavailable")
        return real_import(name, globals_, locals_, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    try:
        reloaded = importlib.reload(types)
        assert (
            reloaded.PropertyMatcher
            == reloaded.Callable[..., reloaded.SerializableData | None]
        )
        assert reloaded.PropertyFilter == reloaded.Callable[..., bool]
    finally:
        monkeypatch.undo()
        importlib.reload(types)

    assert types.PropertyMatcher is not None
    assert types.PropertyFilter is not None
