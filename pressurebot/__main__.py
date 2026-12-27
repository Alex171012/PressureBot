import asyncio
import logging
import sys

from pydantic import ValidationError

from pressurebot.bot import run
from pressurebot.config import Settings


def main() -> None:
    try:
        settings = Settings()
    except ValidationError as exc:
        print("Configuration error. Check .env against .env.example:", file=sys.stderr)
        for error in exc.errors():
            location = ".".join(str(part) for part in error["loc"])
            print(f"- {location}: {error['msg']}", file=sys.stderr)
        raise SystemExit(2) from None

    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        asyncio.run(run(settings))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
