from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


ChatMessage = Mapping[str, str]


class ChatProvider(Protocol):
    def reply(self, messages: Sequence[ChatMessage]) -> str: ...


class GeminiApiError(RuntimeError):
    pass


class GeminiClient:
    def __init__(
        self,
        api_key: str,
        *,
        model: str = "gemini-2.5-flash",
    ) -> None:
        self.api_key = api_key.strip()
        self.model = model.strip()
        if not self.api_key:
            raise ValueError("Gemini API key cannot be empty")
        if not self.model or "/" in self.model:
            raise ValueError("Gemini model must be a non-empty model name")

    def reply(self, messages: Sequence[ChatMessage]) -> str:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{quote(self.model, safe='')}:generateContent"
        )
        body = json.dumps(
            {
                "systemInstruction": {
                    "parts": [
                        {
                            "text": (
                                "You are JARVIS, a helpful personal assistant. "
                                "Answer clearly and do not claim to control the "
                                "phone, location, calendar, or other devices."
                            )
                        }
                    ]
                },
                "contents": [
                    {
                        "role": message["role"],
                        "parts": [{"text": message["text"]}],
                    }
                    for message in messages
                ],
            }
        ).encode("utf-8")
        request = Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": self.api_key,
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=30) as response:
                response_body = response.read(64 * 1024 + 1)
        except HTTPError as error:
            raise GeminiApiError(
                f"Gemini returned HTTP {error.code}"
            ) from error
        except URLError as error:
            raise GeminiApiError("Could not reach Gemini") from error
        except OSError as error:
            raise GeminiApiError("Gemini request timed out or failed") from error

        if len(response_body) > 64 * 1024:
            raise GeminiApiError("Gemini response exceeded the size limit")
        try:
            payload = json.loads(response_body)
            candidates = payload["candidates"]
            parts = candidates[0]["content"]["parts"]
            answer = "\n".join(
                part["text"]
                for part in parts
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ).strip()
        except (IndexError, KeyError, TypeError, json.JSONDecodeError) as error:
            raise GeminiApiError("Gemini returned an invalid response") from error
        if not answer:
            raise GeminiApiError("Gemini returned no text")
        return answer
