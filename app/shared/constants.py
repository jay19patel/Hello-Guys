"""Platform-wide constants shared across modules."""

from typing import Final

DEFAULT_TIMEZONE: Final[str] = "Asia/Kolkata"
DEFAULT_PAGE_SIZE: Final[int] = 20
MAX_PAGE_SIZE: Final[int] = 100
SUPPORTED_CURRENCIES: Final[tuple[str, ...]] = ("INR", "USD", "EUR", "GBP")
DEFAULT_UPLOAD_MAX_BYTES: Final[int] = 25 * 1024 * 1024

# Must divide 60: the worker runs at :00, :10, :20 ... and the page shows the next one.
CALENDAR_SYNC_MINUTES = 10
