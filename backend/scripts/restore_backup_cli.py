from __future__ import annotations

import asyncio
import sys
import zipfile

from sqlalchemy import text

from app.database import AsyncSessionLocal
from app.routers.admin_backup import _restore_db_from_zip, _restore_known_files_from_zip


VERIFY_TABLES = [
    "user",
    "productos_scrapeados",
    "productos_comparados",
    "comparaciones_amazon",
    "worker_devices",
]


async def _count_table(session, table: str) -> int:
    result = await session.execute(text(f'SELECT count(*) FROM "{table}"'))
    return int(result.scalar_one() or 0)


async def main(zip_path: str) -> int:
    with zipfile.ZipFile(zip_path, mode="r") as zf:
        async with AsyncSessionLocal() as session:
            try:
                await _restore_db_from_zip(session, zf)
                await session.execute(text("SET session_replication_role = 'origin'"))
                await session.commit()
            except Exception:
                await session.rollback()
                try:
                    await session.execute(text("SET session_replication_role = 'origin'"))
                except Exception:
                    pass
                raise

        _restore_known_files_from_zip(zf)

    async with AsyncSessionLocal() as session:
        for table in VERIFY_TABLES:
            print(f"{table}: {await _count_table(session, table)}")

    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("usage: restore_backup_cli.py <zip_path>", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(asyncio.run(main(sys.argv[1])))