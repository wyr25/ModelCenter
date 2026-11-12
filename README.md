# ModelCenter

> 把分散在多个厂商的模型能力，变成学生可理解、可调用、可计量的统一后付费 Token API。

## 这是什么

ModelCenter 是一个 LLM API 聚合平台 MVP：

- **上游**：接入 DeepSeek、智谱 GLM 两个渠道，记录模型、成本、限速和健康状态。
- **平台**：统一模型目录、项目/API Key、RPM/TPM/额度限流、429/超时自动切换。
- **下游**：OpenAI 兼容 `/v1/chat/completions`（含流式）+ Claude Messages 非流式映射，按 token 计量并生成月度账单。

一句话链路：

```text
上游套餐/API → 平台额度池 → 限流分发 → 用户调用 → Token 计量 → 后付费账单
```

## 架构

```text
Client (OpenAI SDK / curl / Coding tool)
        │  Authorization: Bearer mc_live_xxx
        ▼
┌──────────────────── FastAPI ────────────────────┐
│ API Key auth → RPM/TPM/credit check             │
│ → route select (public model → upstream)        │
│ → forward (httpx, stream/non-stream)            │
│ → failover (429/5xx/timeout, circuit breaker)   │
│ → metering (usage → cost/price)                 │
│ → usage_logs / billing                          │
└─────────────────────────────────────────────────┘
        │                         │
        ▼                         ▼
   DeepSeek                 智谱 GLM
```

## 快速开始

### 1. 环境

- Python 3.11+
- 两个上游 Key（DeepSeek、智谱 GLM）

```bash
python -m venv .venv
source .venv/Scripts/activate   # Windows Git Bash
pip install -r requirements.txt
cp .env.example .env
# 编辑 .env：
#   1) 生成随机 SECRET_KEY（必填）：
#      python -c "import secrets; print(secrets.token_urlsafe(32))"
#   2) 填入 DEEPSEEK_API_KEY / GLM_API_KEY
python -m app.seed
uvicorn app.main:app --reload
```

打开 http://127.0.0.1:8000 。

### 2. 创建 Key

注册 → `/console/keys` → 生成 Key（明文只显示一次）。

### 3. 调用

```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer mc_live_xxx" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "mc-fast",
    "messages": [{"role": "user", "content": "只回复 ok"}]
  }'
```

流式：

```bash
curl -N http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer mc_live_xxx" \
  -H "Content-Type: application/json" \
  -d '{"model":"mc-fast","stream":true,"messages":[{"role":"user","content":"hi"}]}'
```

## 模型

| 对外模型 | 适用场景 | 输入价 | 输出价 | 上游路由 |
|---|---|---|---|---|
| `mc-fast` | 日常问答、代码补全、轻量 Agent | ¥3/M | ¥12/M | DeepSeek `deepseek-chat`（主）/ GLM `glm-4-flash`（备） |
| `mc-reason` | 复杂推理、数学、长任务 | ¥6/M | ¥24/M | DeepSeek `deepseek-reasoner` |

价格是演示值，可在 [app/seed.py](app/seed.py) 调整。

## 环境变量

| 变量 | 说明 | 默认 |
|---|---|---|
| `DATABASE_URL` | 数据库连接 | `sqlite:///./modelcenter.db` |
| `SECRET_KEY` | 会话签名密钥，必填；默认/占位值会被拒绝 | 无（必须设置） |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | 种子管理员账号；密码留空或 `replace-me` 时生成随机密码并打印一次 | `admin@modelcenter.local` / 随机 |
| `REGISTRATION_CREDIT_MICROS` | 新注册用户的初始额度（微元）；生产建议设 0 | `1000000`（¥1） |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` | DeepSeek 上游 | 空 / `https://api.deepseek.com` |
| `GLM_API_KEY` / `GLM_BASE_URL` | 智谱 GLM 上游 | 空 / `https://open.bigmodel.cn/api/paas/v4` |
| `UPSTREAM_TIMEOUT_SECONDS` | 上游超时秒数 | `60` |

## 关键设计

- **API Key 只存 SHA-256**：明文只在创建时展示一次，吊销后立即失效。
- **整数微元**：1 CNY = 1,000,000 micros，避免浮点误差。
- **上游成本与用户售价分开**：`model_routes` 存成本，`models` 存售价，账单能算毛利。
- **失败请求 0 元**：上游失败时记录 `status=error`、`price_micros=0`。
- **故障切换**：429/5xx/超时按路由优先级切换；连续 3 次失败暂停渠道 60 秒。
- **流式计量**：注入 `stream_options.include_usage=true`，从最后一个 usage chunk 记账。

## 项目数据（实测）

- 上游渠道：2 个（DeepSeek / GLM）
- 对外模型：2 个（`mc-fast` / `mc-reason`）
- 自动化测试：78 个
- 真实 DeepSeek 调用：7 输入 / 1 输出 token，成本 22 微元、售价 33 微元
- 真实故障切换：停用 DeepSeek 后自动切到 GLM，8 / 3 token，成本 0、售价 60 微元
- RPM=1：第二次请求 429，`Retry-After: 59`
- 账单一致性：`summarize_month` 126 微元 = `usage_logs` 直接求和 126 微元
- 同学试用：pending

明细见 [docs/test-log.md](docs/test-log.md)，复盘见 [docs/retrospective.md](docs/retrospective.md)，PRD 见 [docs/prd.md](docs/prd.md)。

## 限制（MVP 有意收窄）

- `/v1/responses` 返回 501；`/v1/messages` 已支持非流式纯文本映射，流式/工具调用待补。
- 限流是进程内固定窗口，多实例部署需换 Redis。
- SQLite 适合单机 MVP；生产建议 PostgreSQL。
- 未做充值/支付，额度是项目级 credit limit。
- 控制台是服务端渲染的极简页面，没有前端框架。

## 测试

```bash
pytest -v
```

测试覆盖鉴权、Key 生命周期、路由、故障切换、限流、额度、计量、流式、控制台和账单。

## 部署

### Docker Compose

```bash
cp .env.example .env   # 填 Key
mkdir -p data
docker compose up -d --build
curl http://127.0.0.1:8000/healthz
```

### 学生云服务器

1. 开一台学生机（阿里云/腾讯云），安全组放行 8000。
2. 安装 Docker。
3. clone 项目，填 `.env`，`docker compose up -d --build`。
4. 访问 `http://<公网IP>:8000`。
5. 生产建议加 Nginx/Caddy 做 HTTPS，并把 `SessionMiddleware` 的 `https_only` 改为 `True`。

## 目录

```text
app/
  main.py           FastAPI app + middleware + 异常处理
  config.py         pydantic-settings 配置
  db.py             SQLAlchemy engine/session
  models.py         七张表
  security.py       bcrypt + API Key 生成/哈希
  deps.py           会话用户 + API Key 鉴权
  rate_limit.py     固定窗口限流
  billing.py        月度账单聚合
  seed.py           幂等种子数据
  gateway/
    router.py       /v1/models, /v1/chat/completions
    upstream.py     路由选择、转发、failover、stream
    metering.py     usage 解析、成本/售价、usage_logs
    quota.py        本月消费
  console/          注册/登录/控制台/Key/用量/账单
  templates/        Jinja2 页面
tests/              自动化测试
docs/tutorials/     接入教程
```

## Roadmap

- [x] Claude Messages 非流式最小映射（`/v1/messages`）
- [ ] Claude Messages 流式与工具调用
- [ ] OpenAI Responses API
- [ ] Redis 限流 + 多实例
- [ ] 管理后台（渠道/模型/路由 CRUD）
- [ ] 真实支付与充值
