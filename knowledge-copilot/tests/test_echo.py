"""第 2 周：Pydantic 入参校验与统一错误信封的最小回归（用 /echo 教学接口）。

守护的不变量：
- 请求体类型/长度不合法时 Pydantic 拦在路由外，统一返回 422 + {"error": {...}}，
  而不是 FastAPI 默认的裸校验格式（前端能稳定走一个错误分支解包）；
- 多余字段被忽略（extra="ignore"），不会因为前端多传字段就 422；
- 业务抛 AppError 走统一信封；未预期异常只回笼统 500，绝不泄漏内部堆栈/路径。
前端类比：Pydantic 相当于后端版 Zod，422 就是 schema 校验失败。
"""

from fastapi.testclient import TestClient

from app.core.errors import AppError
from app.main import app


def test_echo_ok(client: TestClient) -> None:
    r = client.post("/api/v1/echo", json={"message": "ab", "times": 3})
    assert r.status_code == 200
    data = r.json()
    assert data["reply"] == "ababab"
    assert data["request_id"]


def test_echo_default_times(client: TestClient) -> None:
    r = client.post("/api/v1/echo", json={"message": "你好"})
    assert r.status_code == 200
    assert r.json()["reply"] == "你好"


def test_echo_extra_field_is_ignored(client: TestClient) -> None:
    # 多塞字段不应报错（extra="ignore"）
    r = client.post("/api/v1/echo", json={"message": "hi", "hack": 1})
    assert r.status_code == 200


def test_echo_validation_error(client: TestClient) -> None:
    # 空 message + times 越界 → 422，且错误收敛到统一信封后仍能定位到字段
    r = client.post("/api/v1/echo", json={"message": "", "times": 0})
    assert r.status_code == 422
    body = r.json()
    assert body["error"]["code"] == "validation_error"
    fields = {d["field"].split(".")[-1] for d in body["error"]["details"]}
    assert {"message", "times"} <= fields


def test_echo_wrong_type(client: TestClient) -> None:
    r = client.post("/api/v1/echo", json={"message": 123, "times": "x"})
    assert r.status_code == 422


def test_app_error_handler_format(client: TestClient) -> None:
    # 临时挂一个一定会抛 AppError 的路由，验证全局错误格式
    @app.get("/_test/app-error")
    def _raise() -> None:
        raise AppError("demo_not_found", "演示用：资源不存在", status_code=404)

    r = client.get("/_test/app-error")
    assert r.status_code == 404
    assert r.json() == {"error": {"code": "demo_not_found", "message": "演示用：资源不存在"}}


def test_unhandled_error_handler_masks_detail() -> None:
    # 未预期异常：统一 500 信封，且不泄漏内部错误信息。
    # 用 raise_server_exceptions=False 的独立 client（默认 TestClient 会把异常直接抛出）。
    from fastapi.testclient import TestClient as _TC

    @app.get("/_test/boom")
    def _boom() -> None:
        raise RuntimeError("super secret internal detail /etc/passwd")

    quiet = _TC(app, raise_server_exceptions=False)
    r = quiet.get("/_test/boom")
    assert r.status_code == 500
    body = r.json()
    assert body == {"error": {"code": "internal_error", "message": "服务器内部错误"}}
    assert "secret" not in str(body)
