"""Domain exceptions for google_workspace."""

from app.core.exceptions import ExternalServiceError, NotFoundError, ValidationError


class GoogleNotConnectedError(ValidationError):
    """Google Workspace OAuth account has not been connected yet."""

    default_code = "google.not_connected"


class GoogleOAuthError(ValidationError):
    """OAuth PKCE validation or token exchange failed."""

    default_code = "google.oauth_error"


class GoogleApiError(ExternalServiceError):
    """Google Workspace upstream HTTP API call failed."""

    default_code = "google.api_error"


class GoogleFileNotFoundError(NotFoundError):
    """Indexed Google Drive/Sheet file was not found."""

    default_code = "google.file_not_found"
