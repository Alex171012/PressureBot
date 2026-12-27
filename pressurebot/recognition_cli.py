import argparse
import asyncio
import json
from pathlib import Path

from pydantic import ValidationError

from pressurebot.config import Settings
from pressurebot.images import prepare_jpeg
from pressurebot.openrouter import OpenRouterClient, RecognitionError


async def _recognize(settings: Settings, image: Path) -> dict[str, int | None]:
    jpeg = prepare_jpeg(image.read_bytes(), settings.max_image_dimension)
    client = OpenRouterClient(
        api_key=settings.openrouter_api_key.get_secret_value(),
        model=settings.openrouter_model,
        base_url=settings.openrouter_base_url,
        timeout_seconds=settings.openrouter_timeout_seconds,
        max_tokens=settings.openrouter_max_tokens,
        app_url=settings.app_url,
    )
    reading = await client.recognize_jpeg(jpeg)
    return {
        "systolic": reading.systolic,
        "diastolic": reading.diastolic,
        "pulse": reading.pulse,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Test the configured OpenRouter vision model on one local image"
    )
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    try:
        settings = Settings()
        result = asyncio.run(_recognize(settings, args.image))
    except (ValidationError, OSError, RecognitionError, ValueError) as exc:
        parser.exit(1, f"Recognition failed: {exc}\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
