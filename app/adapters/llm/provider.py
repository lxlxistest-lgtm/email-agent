"""Provider returns validated JSON data; it has no application execution powers."""
from typing import Protocol


class LLMError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class LLMProvider(Protocol):
    async def health(self, model: str) -> str: ...
    async def generate_json(self, model: str, messages: list[dict], schema: dict | None = None) -> dict: ...
