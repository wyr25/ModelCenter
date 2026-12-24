# 百炼 Token Plan 上游接入（6 个对外模型）设计

## 背景与目标

ModelCenter 现有 2 个上游渠道（`deepseek`、`glm`）和 2 个对外模型（`mc-fast`、`mc-reason`）。
现在把阿里云百炼 **Token Plan**（OpenAI 兼容端点）接成第三个上游渠道 `bailian`，
并新增 6 个对外模型（`mc-` 前缀别名），让用户在首页模型目录、Playground 和
`/v1/models` 里看到并调用它们。

## 已确认的事实（2026-12-24 实测）

- Base URL：`https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1`
  （Token Plan 的 OpenAI 兼容协议；ModelCenter 上游会拼 `/chat/completions`）。
- 用户提供的是 **Token Plan** 的 Key（`sk-sp-` 开头），不是 Coding Plan 的 Key。
  两者 Base URL 与 Key 不互通。
- 端点 `/models` 返回的模型 + 实测 `chat/completions` 均 HTTP 200 的 6 个：
  `qwen4-max`、`qwen3.8-max`、`qwen3.8-flash`、`glm-5.4`、`deepseek-v4-pro`、
  `deepseek-v4.1-flash-1214`。
- Token Plan 没有之前讨论的 `kimi-k2.5`、`glm-5`、`MiniMax-M2.5`、
  `qwen3.6-plus`、`qwen3.5-plus`。

## 方案

只新增 1 个渠道、6 个对外模型、6 条路由；**不改** `mc-fast` / `mc-reason` 现有路由。
对外模型名使用 `mc-` 前缀别名（与现有 `mc-fast` / `mc-reason` 风格一致）。
上游调用、计量、限流、故障切换、账单全部复用现有网关逻辑，不新增协议代码。

## 渠道定义

| 字段 | 值 |
|---|---|
| `name` | `bailian` |
| `provider` | `bailian` |
| `base_url` | `https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` |
| `api_key_env` | `BAILIAN_API_KEY` |
| `protocol` | `openai` |
| `plan_type` | `Token Plan` |
| `priority` | `2`（排在 deepseek=0、glm=1 之后） |
| `rpm_limit` / `tpm_limit` | `60` / `100000`（沿用默认值） |

配置与密钥解析：

- `Settings` 新增 `bailian_api_key: str = ""`、`bailian_base_url: str = "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"`。
- `resolve_upstream_key()` 的映射表新增 `"BAILIAN_API_KEY": settings.bailian_api_key`。
- `.env.example` 增加空值示例；真实 Key 只写进本地 `.env`（被 `.gitignore` 忽略）。

## 模型与路由

6 个对外模型全部：`protocol="openai"`、`protocols="chat,responses,messages,dashscope"`、
`status="active"`；每条路由 `priority=0`、`input_cost_micros_per_1m=0`、
`output_cost_micros_per_1m=0`（Token Plan 是订阅制，跟现有 GLM 路由的记法一致）。
售价是演示值，可在 `app/seed.py` 调整。

| `public_name` | `display_name` | 上游 `upstream_model_name` | 上下文 | 输入 / 输出价（¥/M） | RPM / TPM |
|---|---|---|---|---|---|
| `mc-qwen4-max` | 千问4 Max | `qwen4-max` | 1,000,000 | 15 / 60 | 60 / 120,000 |
| `mc-qwen3.8-max` | 千问3.8 Max | `qwen3.8-max` | 1,000,000 | 10 / 40 | 60 / 120,000 |
| `mc-qwen3.8-flash` | 千问3.8 Flash | `qwen3.8-flash` | 1,000,000 | 2 / 8 | 120 / 200,000 |
| `mc-glm-5.4` | GLM-5.4 | `glm-5.4` | 1,000,000 | 8 / 32 | 60 / 120,000 |
| `mc-deepseek-v4-pro` | DeepSeek V4 Pro | `deepseek-v4-pro` | 1,000,000 | 6 / 24 | 60 / 120,000 |
| `mc-deepseek-v4.1-flash` | DeepSeek V4.1 Flash | `deepseek-v4.1-flash-1214` | 1,000,000 | 1 / 4 | 120 / 200,000 |

seed 之后数据库行数：渠道 3、对外模型 8、路由 9；seed 保持幂等（重复执行不会新增行，
会更新已有值）。

## 非目标

- 不做管理后台的渠道/模型/路由 CRUD（仍走 `seed.py` / 脚本）。
- 不做 Token Plan Credits、并发 Agent 额度的本地统计；现有 RPM/TPM 与月度金额池不变。
- 不改 `dist/` 下的分发包副本。
- 不改下游四种协议的适配实现。

## 风险与约束

- Token Plan 个人版限本人使用；拿它当多用户网关的上游转发，有额度耗尽/账号风控风险，
  用户已知悉并确认接入。
- 自动化测试不得访问真实上游：网关测试 monkeypatch `send_chat_completion`；
  真实调用只做一次性手动验证。
- `.env` 含真实 Key，不得提交；`.env.example` 只留空值。

## 涉及文件

- `app/config.py`、`app/gateway/upstream.py`、`app/seed.py`、`.env.example`、`.env`
- `tests/test_seed.py`、`tests/test_config.py`（及网关路由测试）
- `README.md`（模型表与环境变量表）
