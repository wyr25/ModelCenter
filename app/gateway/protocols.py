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
