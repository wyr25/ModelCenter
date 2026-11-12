import time
import uuid


class ProtocolError(ValueError):
    pass


class ClaudeMessagesAdapter:
    """Anthropic Messages ↔ OpenAI Chat Completions 的最小映射。

    只支持纯文本，不支持图片、工具调用和流式；遇到不支持的块会明确报错。
    """

    def to_upstream(self, payload: dict) -> dict:
        model = payload.get("model")
        if not isinstance(model, str) or not model:
            raise ProtocolError("model is required")

        max_tokens = payload.get("max_tokens")
        if not isinstance(max_tokens, int) or max_tokens <= 0:
            raise ProtocolError(
                "max_tokens is required and must be a positive integer"
            )

        messages = payload.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ProtocolError("messages is required")

        converted: list[dict] = []
        system = payload.get("system")
        if system:
            if isinstance(system, str):
                converted.append({"role": "system", "content": system})
            elif isinstance(system, list):
                converted.append(
                    {
                        "role": "system",
                        "content": self._join_text_blocks(system),
                    }
                )
            else:
                raise ProtocolError("system must be a string or text blocks")

        for message in messages:
            if not isinstance(message, dict):
                raise ProtocolError("each message must be an object")
            role = message.get("role")
            if role not in ("user", "assistant"):
                raise ProtocolError("message role must be user or assistant")

            content = message.get("content")
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                text = self._join_text_blocks(content)
            else:
                raise ProtocolError(
                    "message content must be a string or text blocks"
                )
            converted.append({"role": role, "content": text})

        upstream = {
            "model": model,
            "messages": converted,
            "max_tokens": max_tokens,
        }
        if "temperature" in payload:
            upstream["temperature"] = payload["temperature"]
        if "top_p" in payload:
            upstream["top_p"] = payload["top_p"]
        if "stop_sequences" in payload:
            upstream["stop"] = payload["stop_sequences"]
        return upstream

    def from_upstream(self, body: dict) -> dict:
        choices = body.get("choices") or []
        if not choices:
            raise ProtocolError("upstream response has no choices")

        choice = choices[0]
        message = choice.get("message") or {}
        content = message.get("content")
        if not isinstance(content, str):
            content = ""

        finish_reason = choice.get("finish_reason")
        stop_reason = {
            "stop": "end_turn",
            "length": "max_tokens",
            "tool_calls": "tool_use",
            "content_filter": "end_turn",
        }.get(finish_reason, "end_turn")

        usage = body.get("usage") or {}
        input_tokens = (
            usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0
        )
        output_tokens = (
            usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0
        )
        raw_id = body.get("id") or uuid.uuid4().hex

        return {
            "id": f"msg_{raw_id}",
            "type": "message",
            "role": "assistant",
            "model": body.get("model"),
            "content": [{"type": "text", "text": content}],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {
                "input_tokens": int(input_tokens),
                "output_tokens": int(output_tokens),
            },
        }

    @staticmethod
    def _join_text_blocks(blocks: list) -> str:
        parts: list[str] = []
        for block in blocks:
            if not isinstance(block, dict):
                raise ProtocolError("content block must be an object")
            if block.get("type") != "text":
                raise ProtocolError(
                    "unsupported content block type: "
                    f"{block.get('type')}"
                )
            text = block.get("text")
            if not isinstance(text, str):
                raise ProtocolError("text block must have a text string")
            parts.append(text)
        return "\n".join(parts)


class OpenAIResponsesAdapter:
    """OpenAI Responses ↔ Chat Completions 的最小映射。

    只支持纯文本；工具调用、图片和多模态输入会明确报错。
    """

    def to_upstream(self, payload: dict) -> dict:
        model = payload.get("model")
        if not isinstance(model, str) or not model:
            raise ProtocolError("model is required")

        if payload.get("tools"):
            raise ProtocolError("tools are not supported yet")
        if payload.get("tool_choice"):
            raise ProtocolError("tool_choice is not supported yet")

        messages: list[dict] = []
        instructions = payload.get("instructions")
        if instructions is not None:
            if not isinstance(instructions, str):
                raise ProtocolError("instructions must be a string")
            if instructions:
                messages.append(
                    {"role": "system", "content": instructions}
                )

        raw_input = payload.get("input")
        if isinstance(raw_input, str):
            if not raw_input:
                raise ProtocolError("input must not be empty")
            messages.append({"role": "user", "content": raw_input})
        elif isinstance(raw_input, list):
            if not raw_input:
                raise ProtocolError("input must not be empty")
            for item in raw_input:
                messages.append(self._message_from_item(item))
        else:
            raise ProtocolError("input must be a string or a list")

        upstream: dict = {"model": model, "messages": messages}

        max_output_tokens = payload.get("max_output_tokens")
        if max_output_tokens is not None:
            if (
                not isinstance(max_output_tokens, int)
                or max_output_tokens <= 0
            ):
                raise ProtocolError(
                    "max_output_tokens must be a positive integer"
                )
            upstream["max_tokens"] = max_output_tokens

        for key in ("temperature", "top_p"):
            if key in payload:
                upstream[key] = payload[key]
        if "stop" in payload:
            upstream["stop"] = payload["stop"]
        return upstream

    def from_upstream(
        self, body: dict, model_name: str | None = None
    ) -> dict:
        choices = body.get("choices") or []
        if not choices:
            raise ProtocolError("upstream response has no choices")

        choice = choices[0]
        message = choice.get("message") or {}
        content = message.get("content")
        if not isinstance(content, str):
            content = ""

        usage = body.get("usage") or {}
        input_tokens = (
            usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0
        )
        output_tokens = (
            usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0
        )
        input_tokens = int(input_tokens)
        output_tokens = int(output_tokens)

        raw_id = body.get("id") or uuid.uuid4().hex
        return {
            "id": f"resp_{raw_id}",
            "object": "response",
            "created_at": int(time.time()),
            "status": "completed",
            "model": model_name or body.get("model"),
            "output": [
                {
                    "type": "message",
                    "id": f"msg_{raw_id}",
                    "status": "completed",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "output_text",
                            "text": content,
                            "annotations": [],
                        }
                    ],
                }
            ],
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": input_tokens + output_tokens,
            },
        }

    def _message_from_item(self, item) -> dict:
        if isinstance(item, str):
            return {"role": "user", "content": item}
        if not isinstance(item, dict):
            raise ProtocolError("each input item must be an object")

        item_type = item.get("type")
        if item_type not in (None, "message"):
            raise ProtocolError(
                f"unsupported input item type: {item_type}"
            )

        role = item.get("role", "user")
        if role not in ("user", "assistant", "system", "developer"):
            raise ProtocolError(
                "input message role must be user, assistant, "
                "system or developer"
            )
        if role == "developer":
            role = "system"

        return {
            "role": role,
            "content": self._content_text(item.get("content")),
        }

    @staticmethod
    def _content_text(content) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if not isinstance(block, dict):
                    raise ProtocolError(
                        "content block must be an object"
                    )
                if block.get("type") not in (
                    "input_text",
                    "output_text",
                    "text",
                ):
                    raise ProtocolError(
                        "unsupported content block type: "
                        f"{block.get('type')}"
                    )
                text = block.get("text")
                if not isinstance(text, str):
                    raise ProtocolError(
                        "text block must have a text string"
                    )
                parts.append(text)
            return "\n".join(parts)
        raise ProtocolError("content must be a string or text blocks")


class DashScopeNativeAdapter:
    """阿里云百炼 DashScope 原生文本生成 ↔ Chat Completions 的最小映射。

    只支持非流式纯文本；流式由路由层明确返回 501。
    """

    _SUPPORTED_PARAMETERS = (
        "max_tokens",
        "temperature",
        "top_p",
        "seed",
        "stop",
    )

    def to_upstream(self, payload: dict) -> dict:
        model = payload.get("model")
        if not isinstance(model, str) or not model:
            raise ProtocolError("model is required")

        raw_input = payload.get("input")
        if not isinstance(raw_input, dict):
            raise ProtocolError("input must be an object")
        messages = raw_input.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ProtocolError("input.messages is required")

        converted: list[dict] = []
        for message in messages:
            if not isinstance(message, dict):
                raise ProtocolError("each message must be an object")
            role = message.get("role")
            if role not in ("system", "user", "assistant"):
                raise ProtocolError(
                    "message role must be system, user or assistant"
                )
            content = message.get("content")
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                parts: list[str] = []
                for block in content:
                    if not isinstance(block, dict):
                        raise ProtocolError(
                            "content block must be an object"
                        )
                    block_text = block.get("text")
                    if not isinstance(block_text, str):
                        raise ProtocolError(
                            "content block must have a text string"
                        )
                    parts.append(block_text)
                text = "\n".join(parts)
            else:
                raise ProtocolError(
                    "message content must be a string or text blocks"
                )
            converted.append({"role": role, "content": text})

        parameters = payload.get("parameters")
        if parameters is None:
            parameters = {}
        if not isinstance(parameters, dict):
            raise ProtocolError("parameters must be an object")
        if parameters.get("tools"):
            raise ProtocolError("tools are not supported yet")

        upstream: dict = {"model": model, "messages": converted}
        for key in self._SUPPORTED_PARAMETERS:
            if key in parameters:
                upstream[key] = parameters[key]
        return upstream

    def from_upstream(
        self, body: dict, model_name: str | None = None
    ) -> dict:
        choices = body.get("choices") or []
        if not choices:
            raise ProtocolError("upstream response has no choices")

        choice = choices[0]
        message = choice.get("message") or {}
        content = message.get("content")
        if not isinstance(content, str):
            content = ""

        usage = body.get("usage") or {}
        input_tokens = int(
            usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0
        )
        output_tokens = int(
            usage.get("output_tokens", usage.get("completion_tokens", 0))
            or 0
        )

        return {
            "output": {
                "choices": [
                    {
                        "finish_reason": choice.get(
                            "finish_reason", "stop"
                        ),
                        "message": {
                            "role": "assistant",
                            "content": [{"text": content}],
                        },
                    }
                ]
            },
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": input_tokens + output_tokens,
            },
            "request_id": body.get("id") or uuid.uuid4().hex,
            "model": model_name or body.get("model"),
        }
