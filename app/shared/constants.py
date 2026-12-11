"""Platform-wide constants shared across modules."""

from typing import Final

DEFAULT_TIMEZONE: Final[str] = "Asia/Kolkata"
DEFAULT_PAGE_SIZE: Final[int] = 20
MAX_PAGE_SIZE: Final[int] = 100
SUPPORTED_CURRENCIES: Final[tuple[str, ...]] = ("INR", "USD", "EUR", "GBP")
DEFAULT_UPLOAD_MAX_BYTES: Final[int] = 25 * 1024 * 1024
