"""Block until the database schema is at the Alembic head revision of this image.

Used as an initContainer so application pods never run against an older schema, regardless of
whether the migration Job was applied before or after the Deployments.

    python -m app.scripts.wait_for_migrations [--timeout 600]
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings

_BACKEND_DIR = Path(__file__).resolve().parents[2]


def expected_heads() -> set[str]:
    cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "migrations"))
    return set(ScriptDirectory.from_config(cfg).get_heads())


async def current_heads() -> set[str]:
    engine = create_async_engine(get_settings().sqlalchemy_url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            return set(
                await conn.run_sync(lambda c: MigrationContext.configure(c).get_current_heads())
            )
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()

    want = expected_heads()
    deadline = time.monotonic() + args.timeout
    last = None
    while time.monotonic() < deadline:
        try:
            have = asyncio.run(current_heads())
            if have == want:
                print(f"schema at head {sorted(want)}", flush=True)
                return 0
            status = f"schema at {sorted(have) or 'empty'}, waiting for {sorted(want)}"
        except Exception as exc:  # noqa: BLE001 - DB may not be up yet
            status = f"database not reachable yet ({type(exc).__name__})"
        if status != last:
            print(status, flush=True)
            last = status
        time.sleep(3)
    print("timed out waiting for migrations", file=sys.stderr, flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
