from fastapi.testclient import TestClient


def test_health_ok(client: TestClient) -> None:
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["request_id"]  # 自动生成的 uuid


def test_health_uses_request_id_header(client: TestClient) -> None:
    # 网关注入的 request id 应被透传
    r = client.get("/api/v1/health", headers={"X-Request-Id": "fixed-id"})
    assert r.status_code == 200
    assert r.json()["request_id"] == "fixed-id"
