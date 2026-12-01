"""Unified error envelope: ``{"error": {"code", "message", "details"}}``."""

from typing import Any


class AppError(Exception):
    """A failure that maps to one HTTP status and one stable error code."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details

    def to_payload(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}


def not_found(code: str, message: str, details: Any = None) -> AppError:
    return AppError(404, code, message, details)


def unauthenticated(code: str, message: str, details: Any = None) -> AppError:
    return AppError(401, code, message, details)


def forbidden(code: str, message: str, details: Any = None) -> AppError:
    return AppError(403, code, message, details)


def conflict(code: str, message: str, details: Any = None) -> AppError:
    return AppError(409, code, message, details)


def unprocessable(code: str, message: str, details: Any = None) -> AppError:
    return AppError(422, code, message, details)
