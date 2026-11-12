# 在 Coding 工具中接入 ModelCenter

> 当前 MVP 支持 OpenAI 兼容的 `/v1/chat/completions`（含流式）、`/v1/responses`（含流式）、
> Claude Messages 非流式纯文本映射，以及阿里云百炼 DashScope 原生非流式入口。  
> Claude Messages 的流式/工具调用、原生接口的流式待补，见文末说明。

## 通用配置

| 配置项 | 值 |
|---|---|
| Base URL | `http://127.0.0.1:8000/v1`（部署后换成公网地址） |
| API Key | `mc_live_xxx` |
| Model | `mc-fast` 或 `mc-reason` |

## 1. OpenAI 兼容工具（Cline / Continue / Codex 类）

大多数工具支持自定义 OpenAI Base URL。设置环境变量或工具设置项：

```bash
export OPENAI_BASE_URL="http://127.0.0.1:8000/v1"
export OPENAI_API_KEY="mc_live_xxx"
```

在工具的模型设置里填：

```text
Provider: OpenAI Compatible
Base URL: http://127.0.0.1:8000/v1
API Key:  mc_live_xxx
Model:    mc-fast
```

验证：

```bash
curl "$OPENAI_BASE_URL/models" -H "Authorization: Bearer $OPENAI_API_KEY"
```

## 2. Codex CLI

Codex 可以用 Responses API 或 Chat Completions。写入 `~/.codex/config.toml`：

```toml
model_provider = "modelcenter"
model = "mc-fast"

[model_providers.modelcenter]
name = "ModelCenter"
base_url = "http://127.0.0.1:8000/v1"
env_key = "MODELCENTER_API_KEY"
wire_api = "responses"   # 也可以改成 "chat"
```

```bash
export MODELCENTER_API_KEY="mc_live_xxx"
```

`wire_api = "responses"` 会走 `/v1/responses`；`wire_api = "chat"` 会走
`/v1/chat/completions`。两条路径都支持流式。

> 当前只做纯文本映射，工具调用（shell/文件编辑）会明确返回不支持；
> Codex 的完整工具调用需要后续补齐。

## 3. Claude Code

Claude Code 使用 Anthropic Messages API（`/v1/messages`），可以这样配置：

```bash
export ANTHROPIC_BASE_URL="http://127.0.0.1:8000"
export ANTHROPIC_AUTH_TOKEN="mc_live_xxx"
```

注意：**当前 `/v1/messages` 支持非流式纯文本**，可以直接验证协议映射：

```bash
curl http://127.0.0.1:8000/v1/messages \
  -H "Authorization: Bearer mc_live_xxx" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "mc-fast",
    "max_tokens": 64,
    "messages": [{"role": "user", "content": "只回复 ok"}]
  }'
```

但 Claude Code 还需要流式与工具调用，因此目前还不能完整使用；流式/工具调用在 Roadmap 里。

## 4. 流式要求

Coding 工具通常默认走流式。ModelCenter 已支持 SSE 透传，并会自动注入：

```json
{"stream_options": {"include_usage": true}}
```

这样最后一个 chunk 会带 `usage`，用于计量。

## 5. 安全提醒

- 不要把 `mc_live_xxx` 写进前端代码或提交到 Git。
- 公网部署建议加 HTTPS，避免 Key 在传输中泄露。
- 给不同工具建不同的 Key，方便单独吊销和看用量。
