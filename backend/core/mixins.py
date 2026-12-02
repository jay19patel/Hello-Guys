"""Shared view helpers and streaming CSV export utilities."""

import csv
import io
from collections.abc import Iterable
from typing import Any

from django.http import StreamingHttpResponse

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def safe_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula injection while keeping values readable."""
    text = "" if value is None else str(value)
    stripped = text.lstrip(" \t\r\n")
    if text and (text[0] in _CSV_FORMULA_PREFIXES or (stripped and stripped[0] in _CSV_FORMULA_PREFIXES)):
        return f"'{text}"
    return text


class _Echo:
    def write(self, value):
        return value


def csv_response(filename: str, headers: list[str], rows: Iterable[list[Any]]) -> StreamingHttpResponse:
    """Stream a UTF-8 CSV download response with constant memory footprint."""

    def _iter():
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(headers)
        yield buf.getvalue()
        for row in rows:
            buf.seek(0)
            buf.truncate(0)
            writer.writerow([safe_csv_cell(cell) for cell in row])
            yield buf.getvalue()

    response = StreamingHttpResponse(_iter(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
