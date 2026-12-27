import argparse
import asyncio
import os
from pathlib import Path

from pressurebot.db import Database
from pressurebot.timeutils import utc_now


async def _run(source: Path, destination: Path | None) -> Path:
    if destination is None:
        stamp = utc_now().strftime("%Y%m%d-%H%M%S")
        destination = source.parent / "backups" / f"pressurebot-{stamp}.db"
    await Database(source).create_backup(destination)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a consistent SQLite backup")
    parser.add_argument("destination", nargs="?", type=Path)
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(os.getenv("DATABASE_PATH", "data/pressurebot.db")),
    )
    args = parser.parse_args()
    destination = asyncio.run(_run(args.source, args.destination))
    print(destination)


if __name__ == "__main__":
    main()
