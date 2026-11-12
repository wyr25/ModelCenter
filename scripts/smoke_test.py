"""ModelCenter 端到端冒烟测试。

用法（在项目根目录）：
    PYTHONPATH=. python scripts/smoke_test.py

会使用真实上游 Key（DEEPSEEK_API_KEY / GLM_API_KEY），因此会产生少量真实费用。
"""

import time

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.billing import summarize_month
from app.db import Base, SessionLocal, engine
from app.gateway.upstream import resolve_upstream_key
from app.main import create_app
from app.models import ApiKey, Project, UsageLog, User, utcnow
from app.rate_limit import limiter
from app.security import generate_api_key, hash_password
from app.seed import seed


def _latest_log(db, key_id):
    return db.scalar(
        select(UsageLog)
        .where(UsageLog.api_key_id == key_id)
        .order_by(UsageLog.id.desc())
    )


def main() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        seed(db)
        stamp = int(time.time())
        user = User(
            email=f"smoke-{stamp}@modelcenter.local",
            password_hash=hash_password("smoke123456"),
            display_name="smoke",
        )
        db.add(user)
        db.flush()
        project = Project(user_id=user.id, name="smoke")
        db.add(project)
        db.flush()
        plaintext, prefix, key_hash = generate_api_key()
        key = ApiKey(
            project_id=project.id,
            name="smoke",
            key_prefix=prefix,
            key_hash=key_hash,
        )
        db.add(key)
        db.commit()
        key_id = key.id
        project_id = project.id
        print(f"smoke key prefix: {prefix}")

    client = TestClient(create_app())
    headers = {"Authorization": f"Bearer {plaintext}"}
    body = {
        "model": "mc-fast",
        "messages": [{"role": "user", "content": "只回复 ok"}],
        "max_tokens": 8,
    }

    print("\n[1] primary channel (DeepSeek)")
    response = client.post("/v1/chat/completions", headers=headers, json=body)
    print("status:", response.status_code)
    print("model:", response.json().get("model"))
    print("usage:", response.json().get("usage"))
    with SessionLocal() as db:
        log = _latest_log(db, key_id)
        if log:
            print(
                "log:",
                log.request_id,
                "channel=", log.channel_id,
                "tokens=", log.input_tokens, "/", log.output_tokens,
                "cost_micros=", log.cost_micros,
                "price_micros=", log.price_micros,
            )

    print("\n[2] failover to GLM")
    if not resolve_upstream_key("GLM_API_KEY"):
        print("GLM_API_KEY not configured; skipped")
    else:
        from app.models import UpstreamChannel

        with SessionLocal() as db:
            channel = db.scalar(
                select(UpstreamChannel).where(
                    UpstreamChannel.name == "deepseek"
                )
            )
            channel.status = "disabled"
            db.commit()
        try:
            response = client.post(
                "/v1/chat/completions", headers=headers, json=body
            )
            print("status:", response.status_code)
            print("model:", response.json().get("model"))
            with SessionLocal() as db:
                log = _latest_log(db, key_id)
                if log:
                    channel = db.get(UpstreamChannel, log.channel_id)
                    print(
                        "log channel=",
                        channel.name if channel else None,
                        "tokens=",
                        log.input_tokens,
                        "/",
                        log.output_tokens,
                        "cost_micros=",
                        log.cost_micros,
                        "price_micros=",
                        log.price_micros,
                        "status=",
                        log.status,
                    )
        finally:
            with SessionLocal() as db:
                channel = db.scalar(
                    select(UpstreamChannel).where(
                        UpstreamChannel.name == "deepseek"
                    )
                )
                channel.status = "active"
                db.commit()

    print("\n[3] RPM 429 + Retry-After")
    limiter.reset()
    with SessionLocal() as db:
        key = db.get(ApiKey, key_id)
        key.rpm_limit = 1
        db.commit()
    first = client.post("/v1/chat/completions", headers=headers, json=body)
    second = client.post("/v1/chat/completions", headers=headers, json=body)
    print("first:", first.status_code)
    print(
        "second:",
        second.status_code,
        "Retry-After=", second.headers.get("Retry-After"),
        "code=", second.json().get("error", {}).get("code"),
    )
    with SessionLocal() as db:
        key = db.get(ApiKey, key_id)
        key.rpm_limit = 60
        db.commit()

    print("\n[4] /v1/responses non-stream")
    response = client.post(
        "/v1/responses",
        headers=headers,
        json={
            "model": "mc-fast",
            "input": "只回复 ok",
            "max_output_tokens": 8,
        },
    )
    print("status:", response.status_code)
    payload = response.json()
    print("object:", payload.get("object"))
    print("text:", payload.get("output", [{}])[0].get("content", [{}])[0].get("text"))
    print("usage:", payload.get("usage"))

    print("\n[5] /v1/responses stream")
    with client.stream(
        "POST",
        "/v1/responses",
        headers=headers,
        json={
            "model": "mc-fast",
            "input": "只回复 ok",
            "max_output_tokens": 8,
            "stream": True,
        },
    ) as stream:
        raw = b"".join(stream.iter_bytes())
    print("status:", stream.status_code)
    print(
        "events:",
        raw.count(b"event:"),
        "completed:",
        b"response.completed" in raw,
    )

    print("\n[6] DashScope native non-stream")
    response = client.post(
        "/api/v1/services/aigc/text-generation/generation",
        headers=headers,
        json={
            "model": "mc-fast",
            "input": {"messages": [{"role": "user", "content": "只回复 ok"}]},
            "parameters": {
                "result_format": "message",
                "max_tokens": 8,
            },
        },
    )
    print("status:", response.status_code)
    payload = response.json()
    print(
        "text:",
        payload.get("output", {})
        .get("choices", [{}])[0]
        .get("message", {})
        .get("content", [{}])[0]
        .get("text"),
    )
    print("usage:", payload.get("usage"))

    print("\n[7] billing consistency")
    with SessionLocal() as db:
        now = utcnow()
        summary = summarize_month(db, project_id, now.year, now.month)
        direct = db.scalar(
            select(func.coalesce(func.sum(UsageLog.price_micros), 0)).where(
                UsageLog.project_id == project_id
            )
        )
        print("summary price_micros:", summary["price_micros"])
        print("direct sum price_micros:", direct)
        print(
            "match:",
            summary["price_micros"] == direct,
            "| requests:",
            summary["requests"],
        )


if __name__ == "__main__":
    main()
