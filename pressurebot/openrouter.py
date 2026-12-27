import base64
import json
import logging
import re
from typing import Any

import httpx

from pressurebot.models import Reading

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """
You extract readings from a blood pressure monitor photo.
Return one JSON object only, with no markdown or explanation.
The object must have exactly three keys: systolic, diastolic and pulse.
Use the monitor labels: SYS/systolic is the upper number, DIA/diastolic is the lower number,
and PULSE/bpm is the heart rate. Values must be integers without units.
If pulse is not clearly visible, set pulse to null.
Do not estimate or invent unreadable values. Do not use other numbers on the screen.
""".strip()

_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "systolic": {
            "description": "The upper SYS blood pressure value as an integer",
            "anyOf": [{"type": "integer"}, {"type": "null"}],
        },
        "diastolic": {
            "description": "The lower DIA blood pressure value as an integer",
            "anyOf": [{"type": "integer"}, {"type": "null"}],
        },
        "pulse": {
            "description": "The PULSE heart rate as an integer, or null if unreadable",
            "anyOf": [{"type": "integer"}, {"type": "null"}],
        },
    },
    "required": ["systolic", "diastolic", "pulse"],
    "additionalProperties": False,
}

_FIELD_ALIASES = {
    "systolic": {
        "systolic",
        "sys",
        "upper",
        "upper_pressure",
        "systolic_pressure",
        "pressure_systolic",
        "верхнее",
        "верхнее_давление",
    },
    "diastolic": {
        "diastolic",
        "dia",
        "lower",
        "lower_pressure",
        "diastolic_pressure",
        "pressure_diastolic",
        "нижнее",
        "нижнее_давление",
    },
    "pulse": {"pulse", "bpm", "heart_rate", "heartrate", "пульс"},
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
        max_tokens: int = 1000,
        app_url: str = "https://github.com/Alex171012/PressureBot",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if max_tokens < 1:
            raise ValueError("max_tokens must be positive")
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_tokens = max_tokens
        self.app_url = app_url
        self.transport = transport

    async def recognize_jpeg(self, jpeg_bytes: bytes) -> Reading:
        encoded = base64.b64encode(jpeg_bytes).decode("ascii")
        payload = self._build_payload(encoded)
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
                try:
                    return _parse_response(response)
                except ResponseParseError as plain_error:
                    # Some providers support vision but reject or ignore json_schema.
                    # Retry only after a successful API response with unusable content.
                    logger.info("Retrying recognition with JSON schema for model %s", self.model)
                    payload["response_format"] = {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "blood_pressure_reading",
                            "strict": False,
                            "schema": _RESPONSE_SCHEMA,
                        },
                    }
                    response = await client.post(
                        f"{self.base_url}/chat/completions", json=payload, headers=headers
                    )
                    try:
                        return _parse_response(response)
                    except ResponseParseError as schema_error:
                        raise ResponseParseError(
                            f"Plain response: {plain_error}; JSON schema response: {schema_error}"
                        ) from schema_error
        except httpx.TimeoutException as exc:
            raise RecognitionError("OpenRouter did not respond in time") from exc
        except httpx.HTTPError as exc:
            raise RecognitionError("Could not connect to OpenRouter") from exc

    def _build_payload(self, encoded_image: str) -> dict[str, Any]:
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "Extract the blood pressure reading from this monitor photo. "
                                "Return only the JSON object with systolic, diastolic and pulse."
                            ),
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{encoded_image}"},
                        },
                    ],
                },
            ],
            "temperature": 0,
            "max_tokens": self.max_tokens,
        }


def _parse_response(response: httpx.Response) -> Reading:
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
    systolic = _required_integer(_field_value(data, "systolic"), "systolic")
    diastolic = _required_integer(_field_value(data, "diastolic"), "diastolic")
    pulse = _optional_integer(_field_value(data, "pulse"), "pulse")
    try:
        return Reading(systolic=systolic, diastolic=diastolic, pulse=pulse)
    except ValueError as exc:
        raise ResponseParseError(str(exc)) from exc


def _field_value(data: dict[str, Any], field: str) -> Any:
    normalized = {
        re.sub(r"[\s-]+", "_", str(key).strip().lower()): value for key, value in data.items()
    }
    for alias in _FIELD_ALIASES[field]:
        if alias in normalized:
            return normalized[alias]
    return None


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
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        match = re.fullmatch(
            r"\s*([+-]?\d+)(?:\.0+)?\s*(?:mm\s*hg|bpm|уд\.?\s*/\s*мин)?\s*",
            value,
            flags=re.IGNORECASE,
        )
        if match is not None:
            return int(match.group(1))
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
    return _sanitize_error_detail(detail)


def _sanitize_error_detail(detail: str) -> str:
    """Keep provider diagnostics without logging URLs, credentials or image data."""

    detail = re.sub(r"https?://\S+", "<redacted-url>", detail)
    detail = re.sub(
        r"(?i)\b(?:sk-or-v1-|github_pat_|ghp_|gho_)[A-Za-z0-9_-]+",
        "<redacted-credential>",
        detail,
    )
    detail = re.sub(r"(?i)(bearer\s+)[^\s,;]+", r"\1<redacted>", detail)
    detail = re.sub(r"(?i)\b[a-f0-9]{32,}\b", "<redacted-id>", detail)
    detail = re.sub(r"[A-Za-z0-9+/]{200,}={0,2}", "<redacted-data>", detail)
    return detail[:500] or "Unknown API error"
