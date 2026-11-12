# 在 Python 中调用 ModelCenter

ModelCenter 的 `/v1/chat/completions` 与 OpenAI Chat Completions 兼容，所以可以直接用 OpenAI 官方 SDK。

## 安装

```bash
pip install openai
```

## 非流式调用

```python
from openai import OpenAI

client = OpenAI(
    api_key="mc_live_xxx",
    base_url="http://127.0.0.1:8000/v1",
)

response = client.chat.completions.create(
    model="mc-fast",
    messages=[
        {"role": "system", "content": "你是一个简洁的助手。"},
        {"role": "user", "content": "用一句话解释什么是 API 网关。"},
    ],
)

print(response.choices[0].message.content)
print(response.usage)  # prompt_tokens / completion_tokens / total_tokens
```

## 流式调用

```python
stream = client.chat.completions.create(
    model="mc-fast",
    messages=[{"role": "user", "content": "写一个 Python 快速排序。"}],
    stream=True,
)

for chunk in stream:
    if chunk.choices and chunk.choices[0].delta.content:
        print(chunk.choices[0].delta.content, end="", flush=True)
```

> 最后一个 chunk 可能只有 `usage`、没有 `choices`，所以要先判断 `chunk.choices`，
> 否则会抛 `IndexError`。这个 usage chunk 就是平台用来计量的数据。

## OpenAI Responses API

```python
response = client.responses.create(
    model="mc-fast",
    input="用一句话解释什么是 API 网关。",
)

print(response.output_text)
print(response.usage)
```

流式：

```python
stream = client.responses.create(
    model="mc-fast",
    input="写一个 Python 快速排序。",
    stream=True,
)

for event in stream:
    if event.type == "response.output_text.delta":
        print(event.delta, end="", flush=True)
```

> 当前是纯文本最小映射；`tools` / 工具调用会返回 400，等后续版本补齐。

## 阿里云百炼原生入口

如果你有按 DashScope 原生格式写的客户端，可以直接打：

```bash
curl http://127.0.0.1:8000/api/v1/services/aigc/text-generation/generation \
  -H "Authorization: Bearer mc_live_xxx" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "mc-fast",
    "input": {"messages": [{"role": "user", "content": "只回复 ok"}]},
    "parameters": {"result_format": "message"}
  }'
```

返回也是 DashScope 形态：

```json
{
  "output": {
    "choices": [
      {"message": {"role": "assistant", "content": [{"text": "ok"}]}}
    ]
  },
  "usage": {"input_tokens": 7, "output_tokens": 1, "total_tokens": 8}
}
```

> 原生入口当前只支持非流式；`X-DashScope-SSE: enable` 会返回 501。

## 不用 SDK，用 httpx

```python
import httpx

resp = httpx.post(
    "http://127.0.0.1:8000/v1/chat/completions",
    headers={"Authorization": "Bearer mc_live_xxx"},
    json={
        "model": "mc-fast",
        "messages": [{"role": "user", "content": "只回复 ok"}],
        "max_tokens": 8,
    },
    timeout=60,
)
resp.raise_for_status()
print(resp.json())
```

## 错误码

| HTTP | error.code | 含义 |
|---|---|---|
| 401 | `invalid_api_key` | Key 缺失、无效或已吊销 |
| 402 | `insufficient_quota` | 本月项目额度用完 |
| 429 | `rate_limit_exceeded` | RPM/TPM 超限，响应头带 `Retry-After` |
| 404 | `model_not_found` | 模型名不在目录里 |
| 502 | `upstream_unavailable` | 所有上游渠道均不可用 |

建议捕获 `openai.APIStatusError`，读取 `e.status_code` 和 `e.response.json()["error"]["code"]`。
