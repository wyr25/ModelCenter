# ModelCenter MVP 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 4 天内交付可部署的 LLM API 聚合平台 MVP：用户/项目/API Key、双上游（DeepSeek + GLM）、OpenAI 兼容转发、Token 计量、限流、故障切换、账单与极简控制台。

**Architecture:** FastAPI 单体应用；SQLAlchemy 2.0 + SQLite；httpx 转发上游；Jinja2 服务端渲染控制台；限流先用进程内固定窗口（接口预留 Redis 实现）；Docker 部署。

**Tech Stack:** Python 3.11、FastAPI、SQLAlchemy 2.0、Pydantic v2、httpx、Jinja2、pytest、Docker。

**Spec:** `ModelCenter｜模型套餐聚合与后付费 Token API.pdf`

## Global Constraints

- Python 3.11+；依赖下限：`fastapi>=0.115`、`sqlalchemy>=2.0`、`pydantic>=2.7`、`httpx>=0.27`。
- 金额一律用整数「微元」存储：1 CNY = 1_000_000 micros；禁止用 float 存钱。
- 上游密钥只从环境变量读取，数据库只存环境变量名；日志/响应不得出现明文 Key。
- 平台 API Key 只存 SHA-256 哈希，明文只在创建时展示一次。
- 所有上游请求超时 60s；自动化测试不得访问真实上游。
- 控制台文案中文；代码标识符英文。
- 每个 Task 结束提交一次 git commit。

## Review Focus

1. **API Key 泄漏**：日志、错误响应、页面不得出现明文 Key；测试断言只出现前缀 `mc_live_xxxx`。
2. **上游 429/超时**：必须自动切下一条路由；测试注入第一条 429、第二条 200。
3. **失败请求计费**：上游失败时 `usage_logs.status=error`、`price_micros=0`，不扣额度；测试覆盖。
4. **并发限流**：RPM 上限内允许、超一条返回 429 + `Retry-After`；测试用可注入时钟。
5. **流式用量**：流式响应必须带 `stream_options.include_usage=true`，并记录最后一个 chunk 的 usage；测试用假 SSE。

---

## Day 1：地基 + 第一条转发链路

### Task 0：仓库与项目骨架

**Files:**
- Create: `requirements.txt`, `.gitignore`, `.env.example`, `pytest.ini`
- Create: `app/__init__.py`, `app/main.py`, `app/config.py`, `app/db.py`
- Create: `tests/conftest.py`, `tests/test_health.py`

**Interfaces:**
- `app/config.py`：`class Settings(BaseSettings)`，字段 `app_name, database_url, secret_key, admin_email, admin_password, deepseek_api_key, deepseek_base_url, glm_api_key, glm_base_url, upstream_timeout_seconds`；`get_settings() -> Settings`（`lru_cache`）。
- `app/db.py`：`Base(DeclarativeBase)`、`engine`、`SessionLocal`、`get_db()` 生成器。
- `app/main.py`：`create_app() -> FastAPI`，注册 `GET /healthz -> {"status": "ok"}`。

**Why:** 先把"服务能启动、测试能跑、配置不写死在代码里"这三件事钉住，后面每个功能才有落脚点。

- [ ] **Step 1: 初始化仓库与目录**

```bash
git init
python -m venv .venv
source .venv/Scripts/activate   # Windows Git Bash
pip install -r requirements.txt
```

- [ ] **Step 2: 写 `tests/test_health.py`**

```python
def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
```

- [ ] **Step 3: 运行测试确认失败**

Run: `pytest tests/test_health.py -v`
Expected: FAIL（`client` fixture 或 app 不存在）

- [ ] **Step 4: 实现 config/db/main 与 conftest**

`tests/conftest.py` 使用临时 SQLite 文件，`TestClient(create_app())`，测试结束删除临时库。fixtures 固定提供：`client, db_session, seeded_user, logged_in, existing_key, api_key_headers, revoked_key_headers`。

- [ ] **Step 5: 运行测试确认通过**

Run: `pytest tests/test_health.py -v`
Expected: PASS

- [ ] **Step 6: 提交**

```bash
git add .
git commit -m "chore: scaffold FastAPI project with healthcheck"
```

---

### Task 1：数据模型（整个项目的地基）

**Files:**
- Create: `app/models.py`
- Create: `tests/test_models.py`

**Interfaces:** 七张表，列名与类型如下（金额字段单位均为 micros）：

```python
class User(Base):          # users
    id: int PK; email: str unique; password_hash: str
    display_name: str; role: str = "user"; created_at: datetime

class Project(Base):       # projects
    id: int PK; user_id: FK users.id; name: str
    credit_limit_micros: int = 10_000_000  # ¥10
    created_at: datetime

class ApiKey(Base):        # api_keys
    id: int PK; project_id: FK projects.id; name: str
    key_prefix: str(16)     # mc_live_ab12
    key_hash: str(64) unique  # sha256 hex
    rpm_limit: int = 60; tpm_limit: int = 100_000
    last_used_at: datetime | None; revoked_at: datetime | None
    created_at: datetime

class UpstreamChannel(Base):  # upstream_channels
    id: int PK; name: str unique        # deepseek / glm
    provider: str; base_url: str
    api_key_env: str                     # 环境变量名，不存明文
    protocol: str = "openai"             # openai | claude | dashscope
    rpm_limit: int = 60; tpm_limit: int = 100_000
    priority: int = 0; status: str = "active"
    failure_count: int = 0; disabled_until: datetime | None
    created_at: datetime

class Model(Base):         # models
    id: int PK; public_name: str unique  # mc-fast / mc-reason
    display_name: str; description: str; scenario: str
    protocol: str = "openai"
    input_price_micros_per_1m: int; output_price_micros_per_1m: int
    context_window: int; status: str = "active"; created_at: datetime

class ModelRoute(Base):    # model_routes
    id: int PK; model_id: FK models.id; channel_id: FK upstream_channels.id
    upstream_model_name: str             # deepseek-chat / glm-4-flash
    input_cost_micros_per_1m: int; output_cost_micros_per_1m: int
    priority: int = 0; status: str = "active"
    UNIQUE(model_id, channel_id, upstream_model_name)

class UsageLog(Base):      # usage_logs
    id: int PK; request_id: str; user_id: int; project_id: int; api_key_id: int
    model_id: int; channel_id: int | None; protocol: str
    upstream_model_name: str | None
    input_tokens: int = 0; output_tokens: int = 0; total_tokens: int = 0
    cost_micros: int = 0; price_micros: int = 0
    status: str; http_status: int; latency_ms: int
    error_code: str | None; error_message: str | None; created_at: datetime
    INDEX(user_id, created_at); INDEX(model_id, created_at)
```

**Why:** 用户、项目、Key、渠道、模型、路由、用量——这七张表把"谁调用、调用哪个模型、走哪个上游、花了多少"全部串起来；后面所有功能只是读写它们。

- [ ] **Step 1: 写 `tests/test_models.py`**

```python
def test_create_user_project_key_and_usage(db_session):
    user = User(email="a@b.c", password_hash="x")
    db_session.add(user); db_session.commit()
    project = Project(user_id=user.id, name="demo")
    db_session.add(project); db_session.commit()
    key = ApiKey(project_id=project.id, name="default",
                 key_prefix="mc_live_ab12", key_hash="a" * 64)
    db_session.add(key); db_session.commit()
    assert key.project.user.email == "a@b.c"
```

- [ ] **Step 2: 运行确认失败**
- [ ] **Step 3: 实现七张表与关系**

`Project.user`、`ApiKey.project`、`ModelRoute.model`、`ModelRoute.channel`、`UsageLog` 的 FK 关系都要建。

- [ ] **Step 4: 运行确认通过**
- [ ] **Step 5: 提交** `feat: add core data model`

---

### Task 2：密码、会话与注册登录

**Files:**
- Create: `app/security.py`, `app/deps.py`
- Create: `app/console/__init__.py`, `app/console/routes.py`
- Create: `app/templates/base.html`, `login.html`, `register.html`
- Create: `tests/test_auth.py`

**Interfaces:**
- `hash_password(password: str) -> str`、`verify_password(password, hashed) -> bool`（bcrypt）。
- `get_current_user(request, db) -> User`：从 session 读 `user_id`，未登录抛 401/重定向。
- `require_admin(user: User) -> None`。
- 路由：`GET/POST /register`、`GET/POST /login`、`POST /logout`。

**Why:** 控制台的"项目/Key/账单"必须知道是谁的；没有登录，后面所有页面都无法做归属校验。

- [ ] **Step 1: 写 `tests/test_auth.py`**

```python
def test_register_then_login(client):
    r = client.post("/register", data={"email": "u@x.com", "password": "pw123456"}, follow_redirects=False)
    assert r.status_code == 303
    r = client.post("/login", data={"email": "u@x.com", "password": "pw123456"}, follow_redirects=False)
    assert r.status_code == 303
    assert client.get("/console").status_code == 200

def test_login_wrong_password(client, seeded_user):
    r = client.post("/login", data={"email": "u@x.com", "password": "bad"}, follow_redirects=False)
    assert r.status_code == 401
```

- [ ] **Step 2: 确认失败 → 实现 → 确认通过**

SessionMiddleware 的 `secret_key` 从 `Settings` 读取；Cookie 设 `httponly=True, samesite="lax"`。

- [ ] **Step 3: 提交** `feat: add register/login with session auth`

---

### Task 3：项目与 API Key 管理

**Files:**
- Modify: `app/security.py`, `app/console/routes.py`, `app/templates/base.html`
- Create: `app/templates/keys.html`
- Create: `tests/test_keys.py`

**Interfaces:**
- `generate_api_key() -> tuple[plaintext, prefix, sha256_hash]`：明文格式 `mc_live_` + 32 位 URL-safe 随机串。
- `hash_api_key(key: str) -> str`：SHA-256 hex。
- 路由：`GET /console/keys`、`POST /console/keys`、`POST /console/keys/{key_id}/revoke`。
- 创建后只在本次响应页面展示明文一次。

**Why:** Key 是"调用归属"的唯一凭证；只存哈希、只显示一次，是生产级做法，也是面试常问的安全点。

- [ ] **Step 1: 写测试**

```python
def test_create_key_returns_plaintext_once_and_stores_hash(client, logged_in):
    r = client.post("/console/keys", data={"name": "laptop"})
    assert "mc_live_" in r.text
    key = db_session.query(ApiKey).one()
    assert key.key_hash == hashlib.sha256(r.text_plaintext).hexdigest()
    assert r.text_plaintext not in db_session.execute(select(ApiKey.key_hash)).scalar()

def test_revoke_key(client, logged_in, existing_key):
    client.post(f"/console/keys/{existing_key.id}/revoke")
    assert existing_key.revoked_at is not None
```

- [ ] **Step 2: 确认失败 → 实现 → 确认通过**
- [ ] **Step 3: 提交** `feat: add project api key management`

---

### Task 4：模型目录与种子数据

**Files:**
- Create: `app/seed.py`
- Modify: `app/console/routes.py`, `app/templates/base.html`
- Create: `app/templates/index.html`
- Create: `tests/test_seed.py`

**Interfaces:**
- `seed(db) -> None`：幂等创建管理员、演示用户/项目、两个渠道、两个对外模型、路由。
- 路由：`GET /`（模型目录，公开）。

种子数据固定值：
- 渠道：`deepseek`（`https://api.deepseek.com`，env `DEEPSEEK_API_KEY`）；`glm`（`https://open.bigmodel.cn/api/paas/v4`，env `GLM_API_KEY`）。
- 模型 `mc-fast`：售价 输入 ¥3/M、输出 ¥12/M；路由 1 `deepseek-chat` 成本 ¥2/M、¥8/M（priority 0）；路由 2 `glm-4-flash` 成本 ¥0、¥0（priority 1，备用）。
- 模型 `mc-reason`：售价 输入 ¥6/M、输出 ¥24/M；路由 `deepseek-reasoner` 成本 ¥4/M、¥16/M。

**Why:** 对外只暴露 `mc-fast` 这样的统一名字，内部再映射到不同厂商的真实模型名——这就是"模型目录 + 上游映射"的核心。

- [ ] **Step 1: 写测试**：`test_seed_is_idempotent`（跑两次不重复）、`test_catalog_lists_public_models`。
- [ ] **Step 2: 实现 `seed()` 与 `python -m app.seed` CLI。**
- [ ] **Step 3: 跑测试并本地执行 `python -m app.seed`。**
- [ ] **Step 4: 提交** `feat: seed channels, models and routes`

---

### Task 5：网关鉴权与 `/v1/models`

**Files:**
- Create: `app/gateway/__init__.py`, `app/gateway/router.py`, `app/schemas.py`
- Modify: `app/main.py`, `app/deps.py`
- Create: `tests/test_gateway_auth.py`

**Interfaces:**
- `get_api_key_context(authorization: str = Header(None), db) -> ApiKeyContext`；`ApiKeyContext(api_key, project, user)`。
- `GET /v1/models` 返回 OpenAI 风格：`{"object": "list", "data": [{"id": "mc-fast", "object": "model", ...}]}`。
- `POST /v1/responses` 与 `POST /v1/messages` 先返回 501，`error.code = "not_implemented"`，响应里写清"当前支持 /v1/chat/completions"。这是有意收窄，不是遗漏。
- 错误统一 OpenAI 风格：`{"error": {"message", "type", "code"}}`。

**Why:** 先只做"认 Key、列模型"，把鉴权链路单独验证；等它稳了再接真转发，排错范围小。

- [ ] **Step 1: 写测试**

```python
def test_missing_key_returns_401(client):
    r = client.get("/v1/models")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_api_key"

def test_valid_key_lists_only_public_models(client, api_key_headers):
    r = client.get("/v1/models", headers=api_key_headers)
    names = [m["id"] for m in r.json()["data"]]
    assert names == ["mc-fast", "mc-reason"]
    assert "deepseek-chat" not in names

def test_revoked_key_returns_401(client, revoked_key_headers):
    assert client.get("/v1/models", headers=revoked_key_headers).status_code == 401

def test_error_response_never_contains_plaintext_key(client):
    r = client.get("/v1/models", headers={"Authorization": "Bearer mc_live_secret_value"})
    assert "mc_live_secret_value" not in r.text

def test_unimplemented_protocols_return_501(client, api_key_headers):
    assert client.post("/v1/responses", headers=api_key_headers, json={}).status_code == 501
    assert client.post("/v1/messages", headers=api_key_headers, json={}).status_code == 501
```

- [ ] **Step 2: 确认失败 → 实现 → 确认通过**
- [ ] **Step 3: 提交** `feat: add api key auth and /v1/models`

---

### Task 6：转发到 DeepSeek（非流式）

**Files:**
- Create: `app/gateway/upstream.py`
- Modify: `app/gateway/router.py`
- Create: `tests/test_gateway_forward.py`

**Interfaces:**

```python
@dataclass(frozen=True)
class RouteCandidate:
    route_id: int; channel_id: int; channel_name: str
    base_url: str; api_key_env: str; protocol: str
    upstream_model: str
    input_cost_micros_per_1m: int; output_cost_micros_per_1m: int
    channel_rpm_limit: int; channel_tpm_limit: int

def select_routes(db, public_model: str) -> list[RouteCandidate]
async def send_chat_completion(route, payload: dict) -> httpx.Response
async def forward_chat_nonstream(db, public_model, payload) -> UpstreamResult
```

`UpstreamResult(ok, status_code, body, route, latency_ms, error_code, error_message)`。

转发规则：把请求体里的 `model` 换成 `route.upstream_model`，其余字段原样透传；响应里的 `model` 改回对外名；`Authorization: Bearer $ENV`。

- [ ] **Step 1: 写测试**（monkeypatch `send_chat_completion`，不访问网络）

```python
async def fake_ok(route, payload):
    assert payload["model"] == "deepseek-chat"
    return httpx.Response(200, json={
        "id": "chatcmpl-1", "object": "chat.completion", "model": "deepseek-chat",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    })

def test_forward_rewrites_model_and_returns_response(client, api_key_headers, monkeypatch):
    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", fake_ok)
    r = client.post("/v1/chat/completions", headers=api_key_headers,
                    json={"model": "mc-fast", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200
    assert r.json()["model"] == "mc-fast"
```

- [ ] **Step 2: 确认失败 → 实现 → 确认通过**
- [ ] **Step 3: 用真实 DeepSeek Key 手工验证一次（不写进自动化测试）**
- [ ] **Step 4: 提交** `feat: proxy chat completions to deepseek`

---

### Task 7：Token 计量与记账

**Files:**
- Create: `app/gateway/metering.py`
- Modify: `app/gateway/router.py`
- Create: `tests/test_metering.py`

**Interfaces:**
- `extract_usage(body: dict) -> tuple[int, int]`：读 `usage.prompt_tokens` / `usage.completion_tokens`；缺失返回 `(0, 0)`。
- `micros_for(tokens: int, price_micros_per_1m: int) -> int`：四舍五入整数微元。
- `compute_cost_and_price(input_tokens, output_tokens, route, model) -> tuple[int, int]`。
- `record_usage(db, ctx, route, model, usage, status, http_status, latency_ms, error) -> UsageLog`。

**Why:** 计费不是"差不多算一下"：必须用整数微元、必须在上游返回后以 `usage` 为准、失败请求必须记 0 元——否则账单会对不上。

- [ ] **Step 1: 写测试**

```python
def test_micros_for_rounds_half_up():
    assert micros_for(1000, 2_000_000) == 2_000      # ¥2/M × 1000 tokens = ¥0.002
    assert micros_for(2000, 8_000_000) == 16_000

def test_success_writes_usage_log(client, api_key_headers, monkeypatch, db_session):
    # 注入 fake upstream（prompt=1000, completion=2000），post 后断言：
    # input_tokens=1000, output_tokens=2000,
    # cost_micros=18_000, price_micros=27_000, status="success"
    ...

def test_upstream_error_records_zero_price(client, api_key_headers, monkeypatch, db_session):
    # fake upstream 返回 500，断言 status="error"、price_micros=0
    ...
```

- [ ] **Step 2: 确认失败 → 实现 → 确认通过**
- [ ] **Step 3: 提交** `feat: meter tokens and record usage`

---

## Day 2：聚合 + 限流 + 故障切换

### Task 8：第二渠道 GLM 与路由优先级

**Files:**
- Modify: `app/seed.py`, `app/gateway/upstream.py`
- Create: `tests/test_routing.py`

**Interfaces:**
- `select_routes` 过滤 `status == "active"` 且 `disabled_until` 为空的渠道，按 `(route.priority, channel.priority, route.id)` 排序。

**Why:** 只有一条路由时，"聚合"只是口号；两条以上才需要"选谁、谁先、谁备用"的规则。

- [ ] **Step 1: 写测试**

```python
def test_mc_fast_has_two_routes_in_priority_order(db_session):
    routes = select_routes(db_session, "mc-fast")
    assert [r.channel_name for r in routes] == ["deepseek", "glm"]

def test_disabled_channel_is_skipped(db_session):
    db_session.query(UpstreamChannel).filter_by(name="deepseek").one().status = "disabled"
    db_session.commit()
    assert [r.channel_name for r in select_routes(db_session, "mc-fast")] == ["glm"]

def test_unknown_model_returns_404(client, api_key_headers):
    r = client.post("/v1/chat/completions", headers=api_key_headers,
                    json={"model": "gpt-4", "messages": []})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "model_not_found"
```

- [ ] **Step 2: 确认失败 → 实现 → 确认通过**
- [ ] **Step 3: 提交** `feat: add glm channel and route ordering`

---

### Task 9：故障切换与熔断

**Files:**
- Modify: `app/gateway/upstream.py`, `app/models.py`
- Create: `tests/test_failover.py`

**Interfaces:**
- 失败判定：`httpx.TimeoutException`、`httpx.HTTPError`、状态码 `{429, 500, 502, 503, 504}`。
- 每次失败 `failure_count += 1`；连续 3 次失败设置 `disabled_until = now + 60s`；成功清零。
- 所有路由失败 → 返回 502，`error.code = "upstream_unavailable"`。

**Why:** 聚合平台的价值之一是"上游挂了用户无感"；没有切换，双渠道只是摆设。

- [ ] **Step 1: 写测试**

```python
def test_failover_to_second_route(client, api_key_headers, monkeypatch):
    calls = []
    async def fake(route, payload):
        calls.append(route.channel_name)
        if route.channel_name == "deepseek":
            return httpx.Response(429, json={"error": {"message": "rate limited"}})
        return httpx.Response(200, json={...正常 usage...})
    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", fake)
    r = client.post("/v1/chat/completions", headers=api_key_headers, json={...})
    assert r.status_code == 200
    assert calls == ["deepseek", "glm"]

def test_all_routes_fail_returns_502(client, api_key_headers, monkeypatch):
    ...

def test_three_failures_disable_channel(db_session):
    ...
```

- [ ] **Step 2: 确认失败 → 实现 → 确认通过**
- [ ] **Step 3: 提交** `feat: add failover and circuit breaker`

---

### Task 10：按 Key 限流（RPM）

**Files:**
- Create: `app/rate_limit.py`
- Modify: `app/gateway/router.py`
- Create: `tests/test_rate_limit.py`

**Interfaces:**

```python
@dataclass
class RateLimitResult:
    allowed: bool; remaining: int; reset_after_seconds: int

class FixedWindowLimiter:
    def __init__(self, now_fn=time.monotonic): ...
    def check(self, key: str, limit: int, window_seconds: int) -> RateLimitResult
    def consume(self, key: str, amount: int, limit: int, window_seconds: int) -> RateLimitResult
```

超限返回 429，`Retry-After: <seconds>`，`error.code = "rate_limit_exceeded"`。Key 维度：`f"rpm:{api_key.id}"`。

**Why:** 没有限流，一个 Key 就能把上游额度打穿；限流是"额度分发"的第一道闸。

- [ ] **Step 1: 写测试**

```python
def test_allows_up_to_limit_then_429(monkeypatch):
    now = [0.0]
    limiter = FixedWindowLimiter(now_fn=lambda: now[0])
    for _ in range(2):
        assert limiter.check("k", 2, 60).allowed
        limiter.consume("k", 1, 2, 60)
    assert not limiter.check("k", 2, 60).allowed
    now[0] = 61.0
    assert limiter.check("k", 2, 60).allowed

def test_keys_are_isolated(...)
def test_rate_limited_response_has_retry_after(client, ...)
```

- [ ] **Step 2: 确认失败 → 实现 → 确认通过**
- [ ] **Step 3: 提交** `feat: add per-key rpm rate limiting`

---

### Task 11：额度（credit limit）与 TPM

**Files:**
- Create: `app/gateway/quota.py`
- Modify: `app/rate_limit.py`, `app/gateway/router.py`
- Create: `tests/test_quota.py`

**Interfaces:**
- `month_spend_micros(db, project_id, now) -> int`：本月 `sum(price_micros)`。
- 超 `project.credit_limit_micros` → 402，`error.code = "insufficient_quota"`。
- TPM：请求前 `check(f"tpm:{api_key.id}", tpm_limit, 60)`；响应后按实际 token `consume`。上游未返回 usage 时按 0 计。

**Why:** RPM 管"次数"，TPM 管"体量"，额度管"钱"；三者缺一，都会出现"次数没超但成本爆了"。

- [ ] **Step 1: 写测试**：超额度 402；TPM 超限 429；成功后 TPM 被扣减。
- [ ] **Step 2: 确认失败 → 实现 → 确认通过**
- [ ] **Step 3: 提交** `feat: add credit quota and tpm limiting`

---

### Task 12：流式转发（SSE）

**Files:**
- Modify: `app/gateway/upstream.py`, `app/gateway/router.py`
- Create: `tests/test_streaming.py`

**Interfaces:**
- 请求体 `stream=true` 时，若未设置 `stream_options`，注入 `{"include_usage": True}`。
- 返回 `StreamingResponse`，逐块透传；在生成器结束时解析最后一个含 `usage` 的 chunk 并记账。
- 客户端断开时也要记账（已产生的用量）。

**Why:** Claude Code、Codex 这类 Coding 工具默认走流式；不支流式，教程里的"接入 Coding 工具"就是假的。

- [ ] **Step 1: 写测试**

```python
def test_stream_passthrough_and_usage_recorded(client, api_key_headers, monkeypatch, db_session):
    async def fake_stream(route, payload):
        yield b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
        yield b'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":3}}\n\n'
        yield b'data: [DONE]\n\n'
    ...
    assert b"hi" in r.content
    log = db_session.query(UsageLog).one()
    assert (log.input_tokens, log.output_tokens) == (7, 3)
```

- [ ] **Step 2: 确认失败 → 实现 → 确认通过**
- [ ] **Step 3: 提交** `feat: support streaming passthrough with usage metering`

---

## Day 3：控制台 + 账单 + 文档 + 部署

### Task 13：控制台页面

**Files:**
- Modify: `app/console/routes.py`
- Create: `app/templates/console.html`, `usage.html`
- Create: `tests/test_console.py`

**Interfaces:**
- `GET /console`：项目概览、本月请求数/Token/费用、最近 10 条调用。
- `GET /console/usage`：分页表格，支持 `?model=` 过滤。
- `GET /console/models`：模型目录 + 调用示例。
- 所有 `/console/*` 必须登录；只能看自己的项目。

**Why:** 控制台是"可解释计量"的可见部分——用户能自己回答"我用了什么、花了多少"。

- [ ] **Step 1: 写测试**：未登录 303/401；登录后只看到自己的数据；跨用户访问返回 404。
- [ ] **Step 2: 实现模板与查询。**
- [ ] **Step 3: 提交** `feat: add user console and usage pages`

---

### Task 14：账单汇总

**Files:**
- Create: `app/billing.py`
- Modify: `app/console/routes.py`
- Create: `tests/test_billing.py`

**Interfaces:**

```python
def summarize_month(db, project_id: int, year: int, month: int) -> dict
# {"requests", "input_tokens", "output_tokens", "cost_micros",
#  "price_micros", "gross_margin_micros", "by_model": [...]}
```

路由：`GET /console/api/billing/summary?month=YYYY-MM`。

**Why:** 账单必须能按模型/时间聚合，才能回答"钱花在哪"；成本与售价分开存，才能算毛利。

- [ ] **Step 1: 写测试**：造 3 条不同模型/日期的 usage，断言聚合值与毛利。
- [ ] **Step 2: 实现 → 确认通过。**
- [ ] **Step 3: 提交** `feat: add monthly billing summary`

---

### Task 15：文档与部署

**Files:**
- Create: `README.md`, `docs/tutorials/get-key.md`, `docs/tutorials/python.md`, `docs/tutorials/node.md`, `docs/tutorials/coding-tools.md`
- Create: `Dockerfile`, `docker-compose.yml`, `.dockerignore`
- Modify: `app/console/routes.py`（`/docs/how-to` 页面）

**Interfaces:**
- `Dockerfile`：`python:3.11-slim`，安装依赖，`uvicorn app.main:app --host 0.0.0.0 --port 8000`。
- `docker-compose.yml`：`env_file: .env`；卷 `./data:/app/data`；`DATABASE_URL=sqlite:////app/data/modelcenter.db`。

**Why:** 交付物不是"我电脑能跑"，而是"别人照着文档能跑通"；部署是简历里"线上地址"的来源。

- [ ] **Step 1: 写 README（架构图、快速开始、环境变量、限制）。**
- [ ] **Step 2: 写三份教程（获取 Key、Python/Node 调用、Coding 工具配置）。**
- [ ] **Step 3: 本地 `docker compose up --build`，访问 `/healthz` 和 `/`。**
- [ ] **Step 4: 部署到学生云服务器（或内网穿透做 demo），记录访问地址。**
- [ ] **Step 5: 提交** `docs: add tutorials and deployment setup`

---

## Day 4：真实调用、用户测试与复盘

### Task 16：端到端验证

**Files:**
- Create: `scripts/smoke_test.py`
- Create: `docs/test-log.md`

**Steps:**
- [ ] 用真实 DeepSeek/GLM Key 各调用 `mc-fast` 一次，记录 request_id、tokens、费用。
- [ ] 触发一次 429（把 Key 的 RPM 设为 1，连续请求两次），确认 `Retry-After`。
- [ ] 停用一个渠道，确认自动切到备用渠道。
- [ ] 验证控制台账单与 `usage_logs` 汇总一致。

### Task 17：PRD、竞品与商业模型

**Files:**
- Create: `docs/prd.md`
- Create: `docs/competitor-matrix.md`

**Content:**
- 竞品拆解一页表：Coding Plan（GLM、Kimi、MiniMax、阿里云百炼、火山方舟）× 维度（价格、额度、限流、协议、适合场景）。
- 模型 API 聚合平台、AI 网关/计量工具各挑 2–3 个，写清"它们有什么、我们为什么不抄/怎么差异化"。
- 商业模型计算口径：`上游成本 → 有效可售额度 → 用户后付费价格 → 毛利`，用真实单价举例算一遍。
- 产品设计：用户旅程（注册 → 建项目 → 建 Key → 调用 → 看账单）与运营者旅程（配渠道 → 配模型 → 看消耗 → 处理异常）。

**Why:** 任务书的交付物之一就是 PRD；更重要的是，面试时"你为什么这样定价、额度怎么算"比"我用了 FastAPI"更能体现产品思考。

- [ ] **Step 1: 写 `docs/competitor-matrix.md`（一页表格，不追求穷尽）。**
- [ ] **Step 2: 写 `docs/prd.md`，包含真实单价算例。**
- [ ] **Step 3: 提交** `docs: add PRD and competitor analysis`

---

### Task 18：用户测试与项目复盘

**Files:**
- Create: `docs/retrospective.md`
- Modify: `README.md`（真实数据）

**Steps:**
- [ ] 找 1–3 名同学，按 `docs/tutorials/python.md` 各完成一次真实调用。
- [ ] 记录：谁、哪天、调用几次、失败几次、反馈一句。
- [ ] 修 1–3 个最高频问题。
- [ ] 写复盘：做了什么、发现什么问题、怎么优化、哪些假设成立/不成立。
- [ ] 简历 bullet 用实测数字（请求数、Token 数、渠道数、p95 延迟、成本/毛利），没有测到的不要写。

---

## 交付边界（4 天内不做）

- OpenAI Responses API 全量实现：返回明确的 501 + 文档说明，架构上预留 `protocol` 字段。
- Claude Messages 全量：Task 18（可选）只做最小映射；不追求工具调用/图片。
- 国内厂商原生接口：选做；用 `protocol` 字段和适配层讲清设计即可。
- 三级额度池：简化为"渠道池 + Key 限额"两级。
- 精美前端：只做可用的 Jinja2 页面，不引入 React。
- 竞品深度拆解：一页表格即可，重点放在"成本 → 可售额度 → 定价 → 毛利"的计算口径。

## Task 19（可选 Stretch）：Claude Messages 最小映射

**Files:** `app/gateway/protocols.py`, `app/gateway/router.py`, `tests/test_protocols.py`

**Why:** 任务书要求"不能只做 OpenAI-compatible"；一个可运行的 Anthropic 协议入口能让这句话在面试里站得住。

- [ ] 定义 `ProtocolAdapter` 接口：`to_upstream(payload) -> dict`、`from_upstream(body) -> dict`。
- [ ] `ClaudeMessagesAdapter`：`system` 拼到 messages、`max_tokens` 必填、响应 `content[0].text` ↔ OpenAI `choices[0].message.content`。
- [ ] 测试：Anthropic 请求 → OpenAI 上游 → Anthropic 响应；usage 正常记账。
- [ ] 提交 `feat: add claude messages protocol adapter (minimal)`
