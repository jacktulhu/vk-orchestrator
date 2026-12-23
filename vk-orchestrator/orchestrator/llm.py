"""Клиент LLM с OpenAI-совместимым API (Groq, OpenRouter) и поддержкой Tool Calling."""
from __future__ import annotations

import asyncio

import httpx


class LLMClient:
    label = None

    def __init__(self, base_url: str, api_key: str, model: str, temperature: float = 0.1):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.model, self.temperature = model, temperature

    async def complete(self, messages: list[dict], tools: list[dict]) -> dict:
        payload = {"model": self.model, "messages": messages, "tools": tools,
                   "tool_choice": "auto", "temperature": self.temperature}
        error = ""
        async with httpx.AsyncClient(timeout=120) as client:
            for attempt in range(5):
                try:
                    response = await client.post(self.url, headers=self.headers, json=payload)
                except httpx.TransportError as exc:
                    error = f"сеть: {exc}"
                else:
                    if response.status_code == 200:
                        data = response.json()
                        if data.get("choices"):
                            return data["choices"][0]["message"]
                        error = str(data.get("error", data))[:500]
                    else:
                        error = f"HTTP {response.status_code}: {response.text[:500]}"
                        # Groq отвечает 400, если модель сформировала неверный вызов
                        retry = response.status_code in (408, 429) or response.status_code >= 500
                        if not retry and "tool_use_failed" not in response.text:
                            break
                await asyncio.sleep(min(2 ** attempt * 2, 30))
        raise RuntimeError(f"LLM недоступна. {error}")
