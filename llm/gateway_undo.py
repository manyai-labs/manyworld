"""Reversible undo-log collection wrappers for transactional replay admission."""
from __future__ import annotations

from typing import Any, Callable, TypeVar


_K = TypeVar("_K")
_V = TypeVar("_V")
_T = TypeVar("_T")


class _UndoDict(dict[_K, _V]):
    """dict subclass recording reversible mutation deltas onto a shared undo stack."""

    __slots__ = ("_undo_stack",)

    def __init__(self, undo_stack: list[list[Callable[[], Any]]]):
        super().__init__()
        self._undo_stack = undo_stack

    def _record(self, fn: Callable[[], Any]) -> None:
        if self._undo_stack:
            self._undo_stack[-1].append(fn)

    def __setitem__(self, key: _K, value: _V) -> None:
        if self._undo_stack:
            if key in self:
                prev = super().__getitem__(key)
                self._record(lambda k=key, v=prev: super(_UndoDict, self).__setitem__(k, v))
            else:
                self._record(lambda k=key: super(_UndoDict, self).pop(k, None))
        super().__setitem__(key, value)

    def __delitem__(self, key: _K) -> None:
        prev = super().__getitem__(key)
        super().__delitem__(key)
        self._record(lambda k=key, v=prev: super(_UndoDict, self).__setitem__(k, v))

    def pop(self, key: _K, *default: Any) -> Any:
        if key in self:
            prev = super().pop(key)
            self._record(lambda k=key, v=prev: super(_UndoDict, self).__setitem__(k, v))
            return prev
        return super().pop(key, *default)

    def popitem(self) -> tuple[_K, _V]:
        k, v = super().popitem()
        self._record(lambda key=k, val=v: super(_UndoDict, self).__setitem__(key, val))
        return k, v

    def setdefault(self, key: _K, default: Any = None) -> Any:
        if key in self:
            return super().__getitem__(key)
        self[key] = default
        return default

    def update(self, *args: Any, **kwargs: Any) -> None:
        if not self._undo_stack:
            super().update(*args, **kwargs)
            return
        merged: dict[Any, Any] = dict(*args, **kwargs)
        for k, v in merged.items():
            self[k] = v

    def __ior__(self, other: Any) -> _UndoDict[_K, _V]:
        self.update(other)
        return self

    def clear(self) -> None:
        if self and self._undo_stack:
            prev = list(self.items())
            self._record(lambda items=prev: super(_UndoDict, self).update(items))
        super().clear()


class _UndoSet(set[_T]):
    """set subclass recording reversible mutation deltas onto a shared undo stack."""

    __slots__ = ("_undo_stack",)

    def __init__(self, undo_stack: list[list[Callable[[], Any]]]):
        super().__init__()
        self._undo_stack = undo_stack

    def _record(self, fn: Callable[[], Any]) -> None:
        if self._undo_stack:
            self._undo_stack[-1].append(fn)

    def add(self, element: _T) -> None:
        if self._undo_stack and element not in self:
            self._record(lambda e=element: super(_UndoSet, self).discard(e))
        super().add(element)

    def discard(self, element: _T) -> None:
        if self._undo_stack and element in self:
            self._record(lambda e=element: super(_UndoSet, self).add(e))
        super().discard(element)

    def remove(self, element: _T) -> None:
        super().remove(element)
        self._record(lambda e=element: super(_UndoSet, self).add(e))

    def pop(self) -> _T:
        element = super().pop()
        self._record(lambda e=element: super(_UndoSet, self).add(e))
        return element

    def clear(self) -> None:
        if self and self._undo_stack:
            prev = tuple(self)
            self._record(lambda items=prev: super(_UndoSet, self).update(items))
        super().clear()

    def update(self, *others: Any) -> None:
        if not self._undo_stack:
            super().update(*others)
            return
        for other in others:
            for item in other:
                self.add(item)

    def difference_update(self, *others: Any) -> None:
        if not self._undo_stack:
            super().difference_update(*others)
            return
        for other in others:
            for item in other:
                self.discard(item)

    def __ior__(self, other: Any) -> _UndoSet[_T]:
        self.update(other)
        return self

    def __isub__(self, other: Any) -> _UndoSet[_T]:
        self.difference_update(other)
        return self

    def intersection_update(self, *others: Any) -> None:
        if not self._undo_stack:
            super().intersection_update(*others)
            return
        keep = set(self)
        keep.intersection_update(*others)
        for item in list(self):
            if item not in keep:
                self.discard(item)

    def __iand__(self, other: Any) -> _UndoSet[_T]:
        self.intersection_update(other)
        return self

    def symmetric_difference_update(self, other: Any) -> None:
        if not self._undo_stack:
            super().symmetric_difference_update(other)
            return
        for item in set(other):
            if item in self:
                self.discard(item)
            else:
                self.add(item)

    def __ixor__(self, other: Any) -> _UndoSet[_T]:
        self.symmetric_difference_update(other)
        return self

__all__ = ["_UndoDict", "_UndoSet"]
