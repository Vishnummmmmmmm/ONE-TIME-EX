"""Model gateway: Ollama, or any OpenAI-compatible API such as Hugging Face."""
from __future__ import annotations

import threading
from dataclasses import dataclass

import httpx

from .config import Settings


class ModelError(Exception):
    """The model could not be reached or gave no usable reply. Safe to retry."""


@dataclass(frozen=True)
class Reply:
    text: str
    tokens: int
    truncated: bool = False


class Gateway:
    def __init__(self, settings: Settings):
        self.s = settings
        self._slots = threading.Semaphore(settings.llm_concurrency)
        headers = {"Authorization": f"Bearer {settings.llm_token}"} if settings.llm_token else {}
        self._http = httpx.Client(timeout=httpx.Timeout(settings.llm_timeout, connect=10), headers=headers)

    def model_for(self, role: str) -> str:
        return self.s.tester_model if role == "tester" else self.s.builder_model

    def chat(self, role: str, system: str, user: str, temperature: float, schema: dict | None = None) -> Reply:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        model, limit = self.model_for(role), self.s.max_output_tokens
        if self.s.provider == "ollama":
            url = f"{self.s.llm_url}/api/chat"
            body = {"model": model, "messages": messages, "stream": False,
                    "options": {"temperature": temperature, "num_predict": limit, "num_ctx": 4096}}
            if schema:
                body["format"] = schema
        else:
            url = f"{self.s.llm_url}/chat/completions"
            body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": limit}
            if schema:
                body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}}
        with self._slots:
            try:
                response = self._http.post(url, json=body)
                response.raise_for_status()
                data = response.json()
            except httpx.HTTPStatusError as exc:
                raise ModelError(f"{model} returned HTTP {exc.response.status_code}") from exc
            except (httpx.HTTPError, ValueError) as exc:
                raise ModelError(f"{model} could not be reached ({type(exc).__name__})") from exc
        try:
            if self.s.provider == "ollama":
                text = data["message"]["content"]
                tokens = data.get("prompt_eval_count", 0) + data.get("eval_count", 0)
                truncated = data.get("done_reason") == "length"
            else:
                text = data["choices"][0]["message"]["content"] or ""
                tokens = data.get("usage", {}).get("total_tokens", 0)
                truncated = data["choices"][0].get("finish_reason") == "length"
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelError(f"{model} sent an unexpected reply") from exc
        # Never treat a reply as free because the provider left out its usage numbers.
        return Reply(text, tokens or (len(system) + len(user) + len(text)) // 3, truncated)

    def ready(self) -> bool:
        path = "/api/tags" if self.s.provider == "ollama" else "/models"
        try:
            response = self._http.get(self.s.llm_url + path, timeout=5)
            if response.status_code != 200:
                return False
            if self.s.provider == "ollama":
                names = {m["name"] for m in response.json().get("models", [])}
                return {self.s.builder_model, self.s.tester_model} <= names
            return True
        except (httpx.HTTPError, ValueError, KeyError):
            return False
