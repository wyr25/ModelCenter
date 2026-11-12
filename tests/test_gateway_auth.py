from app.seed import seed


def test_missing_key_returns_401(client):
    r = client.get("/v1/models")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_api_key"


def test_valid_key_lists_only_public_models(client, api_key_headers, db_session):
    seed(db_session)

    r = client.get("/v1/models", headers=api_key_headers)
    assert r.status_code == 200

    names = [m["id"] for m in r.json()["data"]]
    assert names == ["mc-fast", "mc-reason"]
    assert "deepseek-chat" not in names


def test_revoked_key_returns_401(client, revoked_key_headers):
    r = client.get("/v1/models", headers=revoked_key_headers)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_api_key"


def test_error_response_never_contains_plaintext_key(client):
    r = client.get(
        "/v1/models", headers={"Authorization": "Bearer mc_live_secret_value"}
    )
    assert "mc_live_secret_value" not in r.text


def test_unimplemented_protocols_return_501(client, api_key_headers):
    r = client.post("/v1/responses", headers=api_key_headers, json={})
    assert r.status_code == 501
    assert r.json()["error"]["code"] == "not_implemented"

    r = client.post("/v1/messages", headers=api_key_headers, json={})
    assert r.status_code == 501
    assert r.json()["error"]["code"] == "not_implemented"
