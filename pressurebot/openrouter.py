import base64
import json
import re
from typing import Any

import httpx

from pressurebot.models import Reading

_SYSTEM_PROMPT = """
You extract readings from a blood pressure monitor photo.
Return JSON only, with no markdown or explanation.
Use the monitor labels: SYS/systolic is the upper number, DIA/diastolic is the lower number,
and PULSE/bpm is the heart rate. Do not estimate or invent unreadable values.
If a value is not clearly visible, set it to null.
Do not use values from other numbers on the screen.
""".strip()

_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "systolic": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
        "diastolic": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
        "pulse": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
    },
    "required": ["systolic", "diastolic", "pulse"],
    "additionalProperties": False,
}


class RecognitionError(Exception):
    """Base class for safe, user-displayable recognition failures."""


class OpenRouterAPIError(RecognitionError):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"OpenRouter returned HTTP {status_code}: {detail}")


class ResponseParseError(RecognitionError):
    pass


class OpenRouterClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://openrouter.ai/api/v1",
        timeout_seconds: float = 90,
        app_url: str = "https://github.com/Alex171012/PressureBot",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.app_url = app_url
        self.transport = transport

    async def recognize_jpeg(self, jpeg_bytes: bytes) -> Reading:
        encoded = base64.b64encode(jpeg_bytes).decode("ascii")
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "Extract the blood pressure reading from this monitor photo.",
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{encoded}"},
                        },
                    ],
                },
            ],
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "blood_pressure_reading",
                    "strict": True,
                    "schema": _RESPONSE_SCHEMA,
                },
            },
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": self.app_url,
            "X-Title": "PressureBot",
        }

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout_seconds), transport=self.transport
            ) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions", json=payload, headers=headers
                )
        except httpx.TimeoutException as exc:
            raise RecognitionError("OpenRouter did not respond in time") from exc
        except httpx.HTTPError as exc:
            raise RecognitionError("Could not connect to OpenRouter") from exc

        if response.status_code >= 400:
            raise OpenRouterAPIError(response.status_code, _error_detail(response))

        try:
            response_payload = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise ResponseParseError("OpenRouter returned invalid JSON") from exc
        return parse_reading_response(response_payload)


def parse_reading_response(payload: dict[str, Any]) -> Reading:
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ResponseParseError("OpenRouter response has no message content") from exc

    text = _content_text(content).strip()
    data = _decode_json_object(text)
    systolic = _required_integer(data.get("systolic"), "systolic")
    diastolic = _required_integer(data.get("diastolic"), "diastolic")
    pulse = _optional_integer(data.get("pulse"), "pulse")
    try:
        return Reading(systolic=systolic, diastolic=diastolic, pulse=pulse)
    except ValueError as exc:
        raise ResponseParseError(str(exc)) from exc


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        if parts:
            return "".join(parts)
    raise ResponseParseError("OpenRouter message content is not text")


def _decode_json_object(text: str) -> dict[str, Any]:
    candidate = text
    if candidate.startswith("```"):
        lines = candidate.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        candidate = "\n".join(lines).strip()

    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as exc:
        start = candidate.find("{")
        if start < 0:
            raise ResponseParseError("Model response does not contain a JSON object") from exc
        try:
            value, _ = json.JSONDecoder().raw_decode(candidate[start:])
        except json.JSONDecodeError as exc:
            raise ResponseParseError("Model response contains invalid JSON") from exc
    if not isinstance(value, dict):
        raise ResponseParseError("Model JSON response must be an object")
    return value


def _required_integer(value: Any, field: str) -> int:
    if value is None:
        raise ResponseParseError(f"Model could not clearly read {field}")
    result = _optional_integer(value, field)
    if result is None:  # pragma: no cover - guarded by the check above
        raise ResponseParseError(f"Model could not clearly read {field}")
    return result


def _optional_integer(value: Any, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ResponseParseError(f"{field} must be an integer or null")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"[+-]?\d+", value.strip()):
        return int(value.strip())
    raise ResponseParseError(f"{field} must be an integer or null")


def _error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        error = payload.get("error", payload)
        if isinstance(error, dict) and error.get("message"):
            detail = str(error["message"])
        else:
            detail = str(error)
    except (ValueError, AttributeError):
        detail = response.text
    return detail[:500] or "Unknown API error"
