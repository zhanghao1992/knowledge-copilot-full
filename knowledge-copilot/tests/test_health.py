"""第 1 周：健康检查 /api/v1/health。

- 无需登录，返回 status=ok，供容器/负载均衡做存活探针；
- 每次响应带 request_id：网关注入 X-Request-Id 时透传，否则自动生成 uuid，
  前后端拿同一个 id 就能把一次请求的日志串起来排查。
"""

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
