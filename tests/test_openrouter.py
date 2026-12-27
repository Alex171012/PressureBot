import json

import httpx
import pytest

from pressurebot.models import Reading
from pressurebot.openrouter import (
    OpenRouterAPIError,
    OpenRouterClient,
    ResponseParseError,
    parse_reading_response,
)


def response_with(content) -> dict:
    return {"choices": [{"message": {"content": content}}]}


@pytest.mark.parametrize(
    "content",
    [
        '{"systolic": 120, "diastolic": 80, "pulse": 72}',
        '```json\n{"systolic": "120", "diastolic": "80", "pulse": null}\n```',
        'Result: {"systolic": 120, "diastolic": 80, "pulse": 72}',
    ],
)
def test_parse_reading_response_accepts_supported_json(content: str) -> None:
    reading = parse_reading_response(response_with(content))
    assert reading.systolic == 120
    assert reading.diastolic == 80


def test_parse_reading_response_accepts_content_parts() -> None:
    content = [{"type": "text", "text": '{"systolic":120,"diastolic":80,"pulse":72}'}]
    assert parse_reading_response(response_with(content)) == Reading(120, 80, 72)


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        '{"systolic": null, "diastolic": 80, "pulse": 72}',
        '{"systolic": true, "diastolic": 80, "pulse": 72}',
        '{"systolic": 80, "diastolic": 120, "pulse": 72}',
        '{"systolic": 120.5, "diastolic": 80, "pulse": 72}',
    ],
)
def test_parse_reading_response_rejects_missing_or_invalid_values(content: str) -> None:
    with pytest.raises(ResponseParseError):
        parse_reading_response(response_with(content))


async def test_client_sends_image_and_structured_output_request() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["model"] == "test/vision"
        assert payload["temperature"] == 0
        assert payload["response_format"]["type"] == "json_schema"
        assert request.headers["Authorization"] == "Bearer secret"
        image_part = payload["messages"][1]["content"][1]
        assert image_part["image_url"]["url"].startswith("data:image/jpeg;base64,")
        return httpx.Response(
            200,
            json=response_with('{"systolic":120,"diastolic":80,"pulse":72}'),
        )

    client = OpenRouterClient(
        api_key="secret",
        model="test/vision",
        transport=httpx.MockTransport(handler),
    )
    assert await client.recognize_jpeg(b"jpeg") == Reading(120, 80, 72)


async def test_client_surfaces_api_error_without_credentials() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "Bad model"}})

    client = OpenRouterClient(
        api_key="secret",
        model="bad/model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(OpenRouterAPIError) as error:
        await client.recognize_jpeg(b"jpeg")
    assert error.value.status_code == 400
    assert "Bad model" in str(error.value)
    assert "secret" not in str(error.value)
