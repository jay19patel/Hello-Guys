from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from app.core.database import create_sqlite_engine
from sqlalchemy import Column, DateTime, Integer, MetaData, Table, insert, select


@pytest.mark.asyncio
async def test_sqlite_datetimes_round_trip_as_utc(tmp_path: Path) -> None:
    engine = create_sqlite_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    md = MetaData()
    t = Table(
        "t", md, Column("id", Integer, primary_key=True), Column("at", DateTime(timezone=True))
    )
    ist = timezone(timedelta(hours=5, minutes=30))
    async with engine.begin() as conn:
        await conn.run_sync(md.create_all)
        await conn.execute(insert(t).values(id=1, at=datetime(2026, 1, 1, 10, 0, tzinfo=ist)))
        got = (await conn.execute(select(t.c.at))).scalar_one()
    await engine.dispose()
    assert got == datetime(2026, 1, 1, 4, 30, tzinfo=UTC)
    assert got.tzinfo is not None
