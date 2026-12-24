"""Adapt historical chat providers to the explicit LLM transport contract."""

from __future__ import annotations

from typing import Any

from aiproviders.contracts import LLMRequest, LLMResponse


class ChatTransport:
    """Call a provider with an explicit model and normalize the response."""

    def __init__(self, provider: Any) -> None:
        self.provider = provider

    def complete(self, request: LLMRequest) -> LLMResponse:
        complete = getattr(self.provider, "complete", None)
        if callable(complete) and complete is not self.complete:
            response = complete(request)
            if isinstance(response, LLMResponse):
                return response
        content, usage = self.provider._complete_chat(
            request.messages,
            json_schema=request.schema,
            schema_name=request.schema_name,
            model=request.model,
            max_output_tokens=request.max_output_tokens,
        )
        return LLMResponse(
            content=content or "",
            provider=str(getattr(self.provider, "name", "") or ""),
            model=request.model,
            usage=usage,
        )
