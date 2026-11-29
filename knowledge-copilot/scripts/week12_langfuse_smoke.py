"""第 12 周：Langfuse 链路冒烟（两种模式，密钥只在环境变量里）。

  # ① 本地端到端：不需要云账号，起一个 mock OTLP 接收端，
  #    验证「真实 SDK → gzip OTLP 上报 → trace 父子树 / usage / 脱敏」全链路
  uv run python -m scripts.week12_langfuse_smoke --local

  # ② 真实云免费档：从环境变量读凭据，flush 后到控制台看 trace
  APP_LANGFUSE_PUBLIC_KEY=pk-lf-... APP_LANGFUSE_SECRET_KEY=sk-lf-... \\
    uv run python -m scripts.week12_langfuse_smoke --auth-check

凭据绝不写入文件、不打印、不进 git；本脚本也不会把 key 存到 settings 之外。
"""

from __future__ import annotations

import argparse
import gzip
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from langfuse import Langfuse
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)

from app.observability import (
    configure_tracer,
    langfuse_trace_id,
    reset_trace_context,
    set_trace_context,
    shutdown_tracer,
    span,
)

_OTLP_PATH = "/api/public/otel/v1/traces"
_DEFAULT_HOST = "https://cloud.langfuse.com"
_SECRET_TEXT = "不该上报的用户原文"


def run_trace(request_id: str) -> str:
    """跑一条与线上同形状的 span 树：http → 检索 + LLM → 根收尾。"""
    token = set_trace_context(request_id=request_id, user_id=42, feature="smoke")
    try:
        with span("http.request", method="GET", path="/api/v1/health") as root:
            with span("rag.hybrid_recall") as recall:
                recall.set(hit_count=4, owner_id=42)
            with span("llm.chat", model="smoke-model") as gen:
                gen.set(
                    prompt_tokens=12,
                    completion_tokens=8,
                    content=_SECRET_TEXT,  # sanitize 必须挡住
                )
                gen.event("first_token", detail="细节不上报")
            root.set(status_code=200)
    finally:
        reset_trace_context(token)
    return langfuse_trace_id(request_id)


def build_client(
    *, public_key: str, secret_key: str, base_url: str, timeout: int = 5
) -> Langfuse:
    return Langfuse(
        public_key=public_key,
        secret_key=secret_key,
        base_url=base_url,
        timeout=timeout,
        flush_at=1,
        flush_interval=0.1,
    )


def cloud_credentials() -> tuple[str, str, str]:
    """只读环境变量；兼容 APP_ 前缀与 SDK 标准的 LANGFUSE_*。"""
    public = os.getenv("APP_LANGFUSE_PUBLIC_KEY") or os.getenv(
        "LANGFUSE_PUBLIC_KEY", ""
    )
    secret = os.getenv("APP_LANGFUSE_SECRET_KEY") or os.getenv(
        "LANGFUSE_SECRET_KEY", ""
    )
    host = (
        os.getenv("APP_LANGFUSE_HOST")
        or os.getenv("LANGFUSE_BASE_URL")
        or _DEFAULT_HOST
    )
    if not public or not secret:
        raise SystemExit(
            "缺少 Langfuse 凭据：请设置 APP_LANGFUSE_PUBLIC_KEY / "
            "APP_LANGFUSE_SECRET_KEY（或 LANGFUSE_PUBLIC_KEY / "
            "LANGFUSE_SECRET_KEY）后重试；不需要云账号可加 --local。"
        )
    return public, secret, host


def decode_spans(captured: list[tuple[str, bytes]]) -> list[Any]:
    """把 SDK 发来的 gzip OTLP 包解成 OTel span 列表。"""
    spans: list[Any] = []
    for path, body in captured:
        if _OTLP_PATH not in path:
            continue
        raw = gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body
        request = ExportTraceServiceRequest.FromString(raw)
        for resource in request.resource_spans:
            for scope in resource.scope_spans:
                spans.extend(scope.spans)
    return spans


def attrs_of(otel_span: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for attr in otel_span.attributes:
        kind = attr.value.WhichOneof("value")
        out[attr.key] = str(getattr(attr.value, kind)) if kind else ""
    return out


def local_mode(request_id: str) -> int:
    """起 mock OTLP 端点，检查真实 SDK 报上来的内容与脱敏边界。"""
    captured: list[tuple[str, bytes]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - http.server 规定的方法名
            body = self.rfile.read(int(self.headers.get("content-length", 0)))
            captured.append((self.path, body))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    client = build_client(
        public_key="pk-lf-local-smoke",
        secret_key="sk-lf-local-smoke",
        base_url=f"http://127.0.0.1:{port}",
    )
    trace_id = ""
    try:
        configure_tracer("langfuse", client=client)
        trace_id = run_trace(request_id)
        shutdown_tracer()  # flush + shutdown，保证缓冲区全部吐出
        time.sleep(0.5)
    finally:
        server.shutdown()
        server.server_close()

    spans = decode_spans(captured)
    by_name = {s.name: s for s in spans}
    all_attrs = "\n".join(
        attrs_of(s).get("langfuse.observation.metadata." + k, "")
        for s in spans
        for k in ("content", "external_request_id")
    )
    checks: list[tuple[str, bool]] = [
        ("收到 OTLP 上报", len(captured) > 0),
        ("3 条 span 齐全", len(spans) == 3),
        ("trace_id 全部一致且等于映射值", bool(spans) and all(
            s.trace_id.hex() == trace_id for s in spans
        )),
        (
            "子 span 挂到 http.request 下",
            "http.request" in by_name
            and all(
                by_name[n].parent_span_id == by_name["http.request"].span_id
                for n in ("rag.hybrid_recall", "llm.chat")
                if n in by_name
            ),
        ),
        (
            "LLM 是 generation 且带 usage",
            "llm.chat" in by_name
            and attrs_of(by_name["llm.chat"]).get(
                "langfuse.observation.type"
            )
            == "generation"
            and '"input_tokens": 12'
            in attrs_of(by_name["llm.chat"]).get(
                "langfuse.observation.usage_details", ""
            ),
        ),
        (
            "原始 request id 进 metadata",
            request_id in all_attrs,
        ),
        (
            "敏感原文未上报",
            _SECRET_TEXT not in "\n".join(
                str(attrs_of(s)) for s in spans
            ),
        ),
    ]
    print(
        f"本地 OTLP 端点：127.0.0.1:{port}，收到 {len(captured)} 个请求 / "
        f"{len(spans)} 条 span"
    )
    print(f"trace_id: {trace_id}（X-Request-Id: {request_id}）")
    for label, ok in checks:
        print(f"  [{'OK' if ok else 'FAIL'}] {label}")
    return 0 if all(ok for _, ok in checks) else 1


def cloud_mode(request_id: str, *, auth_check: bool) -> int:
    public, secret, host = cloud_credentials()
    client = build_client(
        public_key=public, secret_key=secret, base_url=host, timeout=10
    )
    if auth_check:
        if not client.auth_check():
            print("[FAIL] auth_check 未通过：检查 key 与 LANGFUSE_HOST 区域")
            client.shutdown()
            return 1
        print("[OK] auth_check 通过")
    configure_tracer("langfuse", client=client)
    trace_id = run_trace(request_id)
    shutdown_tracer()
    print(f"[OK] 已向 {host} 上报一条 3 span 的 trace 并 flush")
    print(f"  X-Request-Id : {request_id}")
    print(f"  trace_id     : {trace_id}")
    print("  到控制台 Traces 里按 trace_id 搜索，或按 "
          "metadata.external_request_id 找这次请求")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--local", action="store_true", help="本地 mock OTLP 端点，不需要云凭据"
    )
    parser.add_argument(
        "--auth-check", action="store_true", help="云模式先校验凭据（会联网）"
    )
    parser.add_argument(
        "--request-id", default=f"w12-smoke-{int(time.time())}", help="自定义请求 id"
    )
    args = parser.parse_args()
    if args.local:
        return local_mode(args.request_id)
    return cloud_mode(args.request_id, auth_check=args.auth_check)


if __name__ == "__main__":
    sys.exit(main())
