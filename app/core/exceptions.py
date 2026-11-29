class EmailAlreadyRegisteredError(Exception):
    """Raised when registration uses an email that already exists."""


class InvalidCredentialsError(Exception):
    """Raised when the email or password does not match a user."""


class TokenExpiredError(Exception):
    """Raised when a JWT access token is past its expiration time."""


class InvalidTokenError(Exception):
    """Raised when a JWT access token cannot be accepted."""


class MonitorNotFoundError(Exception):
    """Raised when a monitor does not exist or belongs to another user."""


class UnsafeUrlError(Exception):
    """Raised when a URL is malformed or points to a non-public destination."""


class UrlResolutionError(UnsafeUrlError):
    """Raised when the host name of a URL cannot be resolved to an address."""
