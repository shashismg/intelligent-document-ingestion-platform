"""Application error types with stable, user-safe codes and messages.

``user_message`` is the only text ever returned to clients. Internal details belong in
logs (without document content).
"""

from http import HTTPStatus


class AppError(Exception):
    code: str = "INTERNAL_ERROR"
    status_code: int = HTTPStatus.INTERNAL_SERVER_ERROR
    user_message: str = "An unexpected error occurred."

    def __init__(self, user_message: str | None = None, *, code: str | None = None) -> None:
        if user_message is not None:
            self.user_message = user_message
        if code is not None:
            self.code = code
        super().__init__(self.user_message)


class NotFoundError(AppError):
    code = "NOT_FOUND"
    status_code = HTTPStatus.NOT_FOUND
    user_message = "The requested resource was not found."


class AuthenticationError(AppError):
    code = "UNAUTHENTICATED"
    status_code = HTTPStatus.UNAUTHORIZED
    user_message = "Authentication is required."


class PermissionDeniedError(AppError):
    code = "FORBIDDEN"
    status_code = HTTPStatus.FORBIDDEN
    user_message = "You do not have permission to perform this action."


class ConflictError(AppError):
    code = "CONFLICT"
    status_code = HTTPStatus.CONFLICT
    user_message = "The request conflicts with the current state of the resource."
