import json
from base64 import b64encode
from typing import AsyncIterator

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionChunk

from .base import (
    LLMProvider,
    LLMMessage,
    LLMRequest,
    LLMResponse,
    LLMUsage,
    ProviderError,
    ToolCall,
    ToolDefinition,
)

PROVIDER_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "grok": "https://api.x.ai/v1",
    "kimi": "https://api.moonshot.cn/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "zhipu": "https://api.z.ai/api/paas/v4",
    "zhipu-coding": "https://api.z.ai/api/coding/paas/v4",
    "ollama": "http://localhost:11434/v1",
}


class OpenAICompatibleProvider(LLMProvider):
    def __init__(self, provider: str, api_key: str, base_url: str | None = None):
        self._provider = provider
        resolved_url = base_url or PROVIDER_BASE_URLS.get(provider, "https://api.openai.com/v1")
        # Fail fast instead of holding the HTTP request open during SDK retry
        # backoff (6s/12s per retry stalls chat for minutes). Callers degrade
        # gracefully (no chart / no databank) rather than timing out in the browser.
        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=resolved_url,
            timeout=45.0,
            max_retries=0,
        )

    def name(self) -> str:
        return self._provider

    def _build_messages(self, req: LLMRequest) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = []
        if req.system_prompt:
            messages.append({"role": "system", "content": req.system_prompt})
        for m in req.messages:
            if req.images:
                # Multimodal content: text + inline image data URLs. Only used
                # by vision calls; the chat path never sets images.
                content: list[dict] = [
                    {"type": "text", "text": m.content},
                    *[
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime};base64,{b64encode(data).decode()}"
                            },
                        }
                        for mime, data in req.images
                    ],
                ]
                messages.append({"role": m.role, "content": content})
            else:
                messages.append({"role": m.role, "content": m.content})
        return messages

    @staticmethod
    def _to_tool(tool: ToolDefinition) -> dict:
        properties: dict[str, dict] = {}
        for name, param in tool.parameters.items():
            schema: dict = {"type": param.type}
            if param.description:
                schema["description"] = param.description
            if param.enum:
                schema["enum"] = param.enum
            if param.type == "array":
                schema["items"] = {"type": param.items_type or "string"}
            properties[name] = schema
        return {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": tool.required,
                    "additionalProperties": False,
                },
            },
        }

    async def _complete(self, req: LLMRequest) -> LLMResponse:
        try:
            kwargs: dict = {}
            if req.tools:
                kwargs["tools"] = [self._to_tool(t) for t in req.tools]
                kwargs["tool_choice"] = "auto"
            if self._provider == "openrouter":
                # Kill thinking at the request, not after the fact. Qwen3 and
                # other hybrid reasoners return their work in reasoning fields
                # with an empty content — which surfaces downstream as "Model
                # returned an empty response". A retry/fallback would cost a
                # second full round trip; disabling it up front costs nothing.
                # Harmless no-op for models without a thinking mode.
                kwargs["extra_body"] = {"reasoning": {"enabled": False}}
            response = await self._client.chat.completions.create(
                model=req.model,
                messages=self._build_messages(req),
                temperature=req.temperature,
                max_tokens=req.max_tokens,
                stream=False,
                **kwargs,
            )
            choice = response.choices[0]
            usage = LLMUsage(
                prompt_tokens=response.usage.prompt_tokens if response.usage else 0,
                completion_tokens=response.usage.completion_tokens if response.usage else 0,
                total_tokens=response.usage.total_tokens if response.usage else 0,
            )
            calls: list[ToolCall] = []
            for call in (choice.message.tool_calls or []):
                try:
                    arguments = json.loads(call.function.arguments or "{}")
                except (TypeError, ValueError):
                    arguments = {}
                calls.append(ToolCall(
                    name=call.function.name,
                    arguments=arguments if isinstance(arguments, dict) else {},
                    call_id=call.id or "",
                ))
            return LLMResponse(
                content=choice.message.content or "",
                provider=self._provider,
                model=response.model,
                usage=usage,
                finish_reason=choice.finish_reason or ("tool_calls" if calls else "stop"),
                tool_calls=calls,
            )
        except Exception as e:
            status = self._map_error(e)
            raise ProviderError(self._provider, str(e), status)

    async def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        # Capture the provider's final usage chunk (both OpenAI-compatible and
        # Gemini send usage on the last chunk) so streaming calls are metered
        # with exact tokens, not the char estimate. Store it on the request
        # object (not the shared provider instance) so concurrent streams for
        # different tenants cannot overwrite each other's usage. Keep the
        # legacy provider attribute for callers/tests that inspect it.
        req.stream_usage = None
        self._last_stream_usage = None
        try:
            kwargs: dict = {
                "model": req.model,
                "messages": self._build_messages(req),
                "temperature": req.temperature,
                "max_tokens": req.max_tokens,
                "stream": True,
            }
            # OpenAI-compatible APIs omit usage in streaming responses unless
            # stream_options.include_usage is requested. Fall back once without
            # the parameter for older compatible servers that reject it.
            if self._provider != "ollama":
                kwargs["stream_options"] = {"include_usage": True}
            try:
                response = await self._client.chat.completions.create(**kwargs)
            except Exception as exc:
                if (
                    "stream_options" in str(exc).lower()
                    and "stream_options" in kwargs
                ):
                    kwargs.pop("stream_options", None)
                    response = await self._client.chat.completions.create(**kwargs)
                else:
                    raise
            async for chunk in response:
                usage_meta = getattr(chunk, "usage", None)
                if usage_meta is not None:
                    value = LLMUsage(
                        prompt_tokens=getattr(usage_meta, "prompt_tokens", 0) or 0,
                        completion_tokens=getattr(usage_meta, "completion_tokens", 0) or 0,
                        total_tokens=getattr(usage_meta, "total_tokens", 0) or 0,
                    )
                    req.stream_usage = value
                    self._last_stream_usage = value
                delta = self._extract_delta(chunk)
                if delta:
                    yield delta
        except Exception as e:
            status = self._map_error(e)
            raise ProviderError(self._provider, str(e), status)

    @staticmethod
    def _extract_delta(chunk: ChatCompletionChunk) -> str | None:
        if chunk.choices and chunk.choices[0].delta:
            return chunk.choices[0].delta.content
        return None

    @staticmethod
    def _map_error(e: Exception) -> int:
        msg = str(e).lower()
        if (
            "401" in msg
            or "missing authentication" in msg
            or "unauthorized" in msg
            or "authentication" in msg
            or "api key" in msg
            or "invalid_api_key" in msg
        ):
            return 401
        if "403" in msg or "forbidden" in msg or "permission" in msg:
            return 403
        if "rate" in msg and "limit" in msg:
            return 429
        if "timeout" in msg:
            return 504
        if "does not exist" in msg or "model" in msg:
            return 502
        return 502
