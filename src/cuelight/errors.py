"""Typed errors with stable machine-readable codes.

Exit-code contract used across the whole CLI:

* ``0`` -- the command answered successfully.
* ``1`` -- a negative answer: the request was well formed but the domain
  refused it (not found, conflict, illegal state transition).
* ``2`` -- unusable input: the caller must fix the arguments.
"""

from __future__ import annotations

from typing import TypeVar

_T = TypeVar("_T")


class CuelightError(Exception):
    """Base error carrying a stable code and a process exit code."""

    exit_code: int = 1
    code: str = "error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code

    def as_dict(self) -> dict[str, str]:
        """Render the error for ``--json`` output."""
        return {"error": self.code, "message": self.message}


class ValidationError(CuelightError):
    """The caller supplied unusable input (exit code 2)."""

    exit_code = 2
    code = "validation"


class NotFoundError(CuelightError):
    """A referenced entity does not exist (exit code 1)."""

    exit_code = 1
    code = "not_found"


class ConflictError(CuelightError):
    """The request clashes with existing state (exit code 1)."""

    exit_code = 1
    code = "conflict"


class StateError(CuelightError):
    """An illegal state-machine transition was attempted (exit code 1)."""

    exit_code = 1
    code = "state"


def require_not_none(value: _T | None, name: str) -> _T:
    """Narrow an internal invariant, raising a typed error if broken.

    Replaces bare ``assert value is not None`` control flow: the
    invariant is enforced in optimised runs too, and a violation
    surfaces as a typed :class:`StateError` with a stable code
    instead of an ``AssertionError`` traceback.
    """
    if value is None:
        raise StateError(
            f"internal invariant violated: {name} is missing",
            code="invariant_violated",
        )
    return value
