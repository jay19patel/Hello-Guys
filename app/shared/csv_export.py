"""Formula-injection-safe async CSV streaming export utilities."""

import csv
import io
from collections.abc import Iterable, Sequence
from typing import Any

from fastapi.responses import StreamingResponse

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula injection vectors on stringified CSV cells."""
    if value is None:
        return ""
    text = str(value)
    if text and text[0] in _FORMULA_PREFIXES:
        return f"'{text}"
    return text


def csv_streaming_response(
    *,
    filename: str,
    headers: Sequence[str],
    rows: Iterable[Sequence[Any]],
) -> StreamingResponse:
    """Stream RFC-4180 CSV with UTF-8 BOM and formula-injection protection."""

    def _generate() -> Iterable[bytes]:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([safe_csv_cell(col) for col in headers])
        yield ("\ufeff" + buf.getvalue()).encode("utf-8")
        buf.seek(0)
        buf.truncate(0)

        for row in rows:
            writer.writerow([safe_csv_cell(cell) for cell in row])
            yield buf.getvalue().encode("utf-8")
            buf.seek(0)
            buf.truncate(0)

    safe_name = filename.replace('"', "")
    return StreamingResponse(
        _generate(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )
