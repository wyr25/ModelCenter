# 百炼 Token Plan 上游接入 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 给 ModelCenter 新增阿里云百炼 Token Plan 上游渠道 `bailian`，并新增 6 个 `mc-` 前缀对外模型，用户可在目录/Playground/`/v1/models` 中调用。

**Architecture:** 复用现有 `upstream_channels → models → model_routes` 结构与 OpenAI 兼容转发链路；只加配置字段、密钥解析映射和 seed 数据，不改网关协议适配。

**Tech Stack:** Python 3.14（.venv）、FastAPI、SQLAlchemy 2、pytest。

**Spec:** `docs/superpowers/specs/2026-12-24-bailian-token-plan-upstream-design.md`

## Global Constraints

- 金额一律整数「微元」：1 CNY = 1,000,000 micros；售价/成本常量写成 `15_000_000` 这种形式。
- 上游密钥只从环境变量 / Settings 读，数据库只存环境变量名（`BAILIAN_API_KEY`）；不得写进代码或测试断言。
- 自动化测试不得访问真实上游（网关测试 monkeypatch `send_chat_completion`）。
- 控制台文案中文；代码标识符英文。
- 不提交 git（用户未要求 commit）；`.env` 已在 `.gitignore` 中。
- 模型 ID 区分大小写：`qwen4-max`、`qwen3.8-max`、`qwen3.8-flash`、`glm-5.4`、`deepseek-v4-pro`、`deepseek-v4.1-flash-1214`。

## Review Focus

1. **密钥解析**：`resolve_upstream_key("BAILIAN_API_KEY")` 在环境变量缺失时回落到 `Settings.bailian_api_key`，不能抛 KeyError。
2. **seed 幂等**：连续 `seed(db)` 两次，渠道/模型/路由数仍为 3 / 8 / 9，且已有行按定义更新。
3. **上游模型名改写**：调用 `mc-qwen4-max` 时发给上游的 `model` 必须是 `qwen4-max`，响应里的 `model` 必须改回 `mc-qwen4-max`（现有 `forward_chat_nonstream` 已做，测试钉住）。
4. **既有模型不受影响**：`mc-fast` 路由仍是 `["deepseek", "glm"]`，价格/限速不变。
5. **对外可见性**：`/v1/models` 与首页 `/` 能看到 6 个新 `public_name` 和路由节点 `bailian / <upstream>`；`/admin` 渠道池出现 `bailian`。

---

### Task 1: Settings 与上游密钥解析

**Files:**
- Modify: `app/config.py:25-28`
- Modify: `app/gateway/upstream.py:124-132`
- Modify: `.env.example:12-13`
- Test: `tests/test_config.py`、`tests/test_bailian_upstream.py`（新建）

**Interfaces:**
- Consumes: 现有 `Settings(BaseSettings)`、`get_settings()`、`resolve_upstream_key(env_name: str) -> str`
- Produces: `Settings.bailian_api_key: str = ""`、`Settings.bailian_base_url: str = "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"`；`resolve_upstream_key` 支持 `"BAILIAN_API_KEY"`

- [ ] **Step 1: 写失败测试**

`tests/test_config.py` 追加：

```python
def test_bailian_defaults():
    settings = Settings(secret_key="x" * 32)
    assert settings.bailian_api_key == ""
    assert settings.bailian_base_url == (
        "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    )


def test_bailian_api_key_from_settings():
    settings = Settings(secret_key="x" * 32, bailian_api_key="sk-sp-test")
    assert settings.bailian_api_key == "sk-sp-test"
```

`tests/test_bailian_upstream.py` 新建：

```python
from types import SimpleNamespace

from app.gateway import upstream


def test_resolve_upstream_key_falls_back_to_settings(monkeypatch):
    monkeypatch.delenv("BAILIAN_API_KEY", raising=False)
    monkeypatch.setattr(
        upstream,
        "get_settings",
        lambda: SimpleNamespace(
            deepseek_api_key="", glm_api_key="", bailian_api_key="sk-sp-from-settings"
        ),
    )

    assert upstream.resolve_upstream_key("BAILIAN_API_KEY") == "sk-sp-from-settings"


def test_resolve_upstream_key_prefers_environment(monkeypatch):
    monkeypatch.setenv("BAILIAN_API_KEY", "sk-sp-from-env")
    assert upstream.resolve_upstream_key("BAILIAN_API_KEY") == "sk-sp-from-env"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_config.py tests/test_bailian_upstream.py -v`
Expected: FAIL（`bailian_api_key` 不存在 / 返回空串）

- [ ] **Step 3: 实现最小代码**

`app/config.py` 的 `Settings` 中、`glm_base_url` 之后新增：

```python
    bailian_api_key: str = ""
    bailian_base_url: str = (
        "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    )
```

`app/gateway/upstream.py` 的 `resolve_upstream_key` 映射表新增：
`"BAILIAN_API_KEY": settings.bailian_api_key`。

`.env.example` 的 `GLM_BASE_URL` 之后新增：

```dotenv
BAILIAN_API_KEY=
BAILIAN_BASE_URL=https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
```

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_config.py tests/test_bailian_upstream.py -v`
Expected: PASS

---

### Task 2: Seed 渠道、6 个对外模型与路由

**Files:**
- Modify: `app/seed.py`
- Test: `tests/test_seed.py`、`tests/test_routing.py`

**Interfaces:**
- Consumes: `Settings.bailian_base_url`（Task 1）、`_ensure_route(...)`
- Produces: 渠道 `bailian`；6 个 `Model` 行与 6 条 `ModelRoute` 行（`public_name` → `upstream_model_name` 见 spec 表）

- [ ] **Step 1: 写失败测试**

`tests/test_seed.py` 更新计数并追加新测试：

```python
def test_seed_is_idempotent(db_session):
    seed(db_session)
    seed(db_session)

    assert db_session.scalar(select(func.count()).select_from(User)) == 1
    assert (
        db_session.scalar(select(func.count()).select_from(UpstreamChannel))
        == 3
    )
    assert db_session.scalar(select(func.count()).select_from(Model)) == 8
    assert db_session.scalar(select(func.count()).select_from(ModelRoute)) == 9


def test_seed_adds_bailian_channel_and_six_models(db_session):
    seed(db_session)
    channel = db_session.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "bailian")
    )
    assert channel is not None
    assert channel.provider == "bailian"
    assert channel.plan_type == "Token Plan"
    assert channel.protocol == "openai"
    assert channel.api_key_env == "BAILIAN_API_KEY"
    assert channel.base_url == (
        "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    )

    expected = {
        "mc-qwen4-max": "qwen4-max",
        "mc-qwen3.8-max": "qwen3.8-max",
        "mc-qwen3.8-flash": "qwen3.8-flash",
        "mc-glm-5.4": "glm-5.4",
        "mc-deepseek-v4-pro": "deepseek-v4-pro",
        "mc-deepseek-v4.1-flash": "deepseek-v4.1-flash-1214",
    }
    for public_name, upstream_name in expected.items():
        model = db_session.scalar(
            select(Model).where(Model.public_name == public_name)
        )
        assert model is not None
        assert model.status == "active"
        assert model.context_window == 1_000_000
        assert len(model.routes) == 1
        route = model.routes[0]
        assert route.channel_id == channel.id
        assert route.upstream_model_name == upstream_name
        assert route.input_cost_micros_per_1m == 0
        assert route.output_cost_micros_per_1m == 0


def test_catalog_lists_bailian_routes(client, db_session):
    seed(db_session)
    r = client.get("/")
    assert r.status_code == 200
    assert "mc-qwen4-max" in r.text
    assert "mc-qwen3.8-flash" in r.text
    assert "mc-deepseek-v4.1-flash" in r.text
    assert "bailian / qwen4-max" in r.text
    assert "bailian / deepseek-v4.1-flash-1214" in r.text
    # 既有档位不受影响
    assert "deepseek-chat" in r.text
    assert "glm-4-flash" in r.text
```

`tests/test_routing.py` 追加：

```python
def test_bailian_models_route_to_single_bailian_channel(db_session):
    seed(db_session)
    for public_name in (
        "mc-qwen4-max",
        "mc-qwen3.8-max",
        "mc-qwen3.8-flash",
        "mc-glm-5.4",
        "mc-deepseek-v4-pro",
        "mc-deepseek-v4.1-flash",
    ):
        routes = select_routes(db_session, public_name)
        assert [r.channel_name for r in routes] == ["bailian"]
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_seed.py tests/test_routing.py -v`
Expected: FAIL（渠道/模型数仍为 2/2、找不到 `bailian`）

- [ ] **Step 3: 实现 `app/seed.py`**

在 `glm` 渠道块之后，新增 `bailian` 渠道的「查不到就建、查到就更新」块：
`name="bailian"`, `provider="bailian"`, `base_url=settings.bailian_base_url`,
`api_key_env="BAILIAN_API_KEY"`, `protocol="openai"`, `plan_type="Token Plan"`, `priority=2`。

定义一个模块级常量表（字段顺序固定）：

```python
_BAILIAN_MODELS = (
    # public_name, display_name, upstream_model_name, description, scenario,
    # input_price, output_price, context_window, rpm, tpm
    (
        "mc-qwen4-max", "千问4 Max", "qwen4-max",
        "通义千问新一代旗舰多模态模型，适合复杂推理、编程与智能体任务。",
        "复杂推理、编程开发、前端设计、复杂智能体",
        15_000_000, 60_000_000, 1_000_000, 60, 120_000,
    ),
    (
        "mc-qwen3.8-max", "千问3.8 Max", "qwen3.8-max",
        "通义千问 3.8 旗舰，百万上下文，适合工程级项目与长程任务。",
        "工程级项目、长程自主开发、多工具调度",
        10_000_000, 40_000_000, 1_000_000, 60, 120_000,
    ),
    (
        "mc-qwen3.8-flash", "千问3.8 Flash", "qwen3.8-flash",
        "通义千问 3.8 轻量高速档，百万上下文，兼顾效果与响应速度。",
        "日常问答、代码辅助、智能体协作",
        2_000_000, 8_000_000, 1_000_000, 120, 200_000,
    ),
    (
        "mc-glm-5.4", "GLM-5.4", "glm-5.4",
        "智谱新一代旗舰模型，支持百万上下文与 128K 输出。",
        "编程开发、长程复杂任务、视频/游戏/3D 场景",
        8_000_000, 32_000_000, 1_000_000, 60, 120_000,
    ),
    (
        "mc-deepseek-v4-pro", "DeepSeek V4 Pro", "deepseek-v4-pro",
        "DeepSeek V4 Pro，原生百万上下文，擅长数学推理与专业代码。",
        "数学逻辑、复杂推理、专业代码、深度研究",
        6_000_000, 24_000_000, 1_000_000, 60, 120_000,
    ),
    (
        "mc-deepseek-v4.1-flash", "DeepSeek V4.1 Flash",
        "deepseek-v4.1-flash-1214",
        "DeepSeek V4.1 Flash-1214，1M 上下文，强化长程任务与电脑操作能力。",
        "长程智能体、并行工具调用、Computer Use、性价比场景",
        1_000_000, 4_000_000, 1_000_000, 120, 200_000,
    ),
)
```

对表中每一项执行「按 `public_name` 查不到就建、查到就更新」的 `Model` 块
（`protocol="openai"`, `protocols="chat,responses,messages,dashscope"`,
`status="active"`），再调用
`_ensure_route(db, model, bailian, upstream_model_name, 0, 0, 0)`。

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_seed.py tests/test_routing.py -v`
Expected: PASS

---

### Task 3: 网关端到端路由测试 + 本地接入与真实验证

**Files:**
- Test: `tests/test_bailian_upstream.py`（追加）
- Modify: `.env`（本地，不提交）、`README.md`
- Run: `python -m app.seed`（本地库）、真实调用验证

**Interfaces:**
- Consumes: Task 1 的 `resolve_upstream_key`、Task 2 的 seed 数据、现有 `forward_chat_nonstream`
- Produces: 可用的本地 ModelCenter 与文档

- [ ] **Step 1: 写网关测试（先失败）**

`tests/test_bailian_upstream.py` 追加：

```python
import httpx
import pytest

from app.models import UsageLog
from app.seed import seed


@pytest.mark.anyio
async def test_mc_qwen4_max_routes_to_bailian_with_upstream_model_name(
    db_session, monkeypatch
):
    seed(db_session)
    captured = {}

    async def fake_send(route, payload):
        captured["channel"] = route.channel_name
        captured["model"] = payload["model"]
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "model": payload["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 2,
                    "total_tokens": 12,
                },
            },
        )

    monkeypatch.setattr(
        "app.gateway.upstream.send_chat_completion", fake_send
    )
    result = await upstream.forward_chat_nonstream(
        db_session,
        "mc-qwen4-max",
        {"model": "mc-qwen4-max", "messages": [{"role": "user", "content": "hi"}]},
    )

    assert result.ok
    assert captured == {"channel": "bailian", "model": "qwen4-max"}
    assert result.body["model"] == "mc-qwen4-max"


def test_v1_models_lists_bailian_public_models(
    client, api_key_headers, db_session
):
    seed(db_session)
    r = client.get("/v1/models", headers=api_key_headers)
    assert r.status_code == 200
    ids = {m["id"] for m in r.json()["data"]}
    assert {
        "mc-qwen4-max",
        "mc-qwen3.8-max",
        "mc-qwen3.8-flash",
        "mc-glm-5.4",
        "mc-deepseek-v4-pro",
        "mc-deepseek-v4.1-flash",
    } <= ids
```

- [ ] **Step 2: 运行测试确认通过/失败边界**

Run: `.venv/Scripts/python.exe -m pytest tests/test_bailian_upstream.py -v`
Expected: 如果 Task 2 已正确完成则 PASS；否则修正实现直到 PASS。
（若 `anyio` 未安装，改用现有测试相同的 async 写法：参考 `tests/test_gateway_forward.py` 中 async 测试的写法，不要新增依赖。）

- [ ] **Step 3: 写本地 `.env`**

`.env` 追加（真实 Key，仅本地）：

```dotenv
BAILIAN_API_KEY=<用户提供的 Token Plan Key>
```

- [ ] **Step 4: 跑全量测试**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: 全部 PASS

- [ ] **Step 5: 本地库 seed 并验证**

Run: `.venv/Scripts/python.exe -m app.seed`
Expected: `seed ok`

再对本地库检查渠道/模型/路由已就位（脚本/查询），并通过应用网关发一次真实请求
（`mc-qwen3.8-flash`，短 prompt），确认响应 `model` 为对外别名、`usage_logs`
记录 `channel=bailian` 与 `upstream_model=deepseek-v4.1-flash-1214`（或所选模型对应值），
且控制台 `/` 与 `/admin` 能看到新模型/渠道。

- [ ] **Step 6: 更新 README**

- 「模型」表追加 6 行新模型（对外名、场景、协议、限速、价格、上游路由）。
- 「环境变量」表追加 `BAILIAN_API_KEY` / `BAILIAN_BASE_URL` 两行。
- 「项目数据（实测）」不变或按需更新。
