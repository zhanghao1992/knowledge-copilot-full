/**
 * 接口演练页 —— 对应第 1 周的 /hello、/echo 与第 12 周将扩展的 /health。
 * 用来直观验证：request_id 链路、Pydantic 422 校验、后端连通性。
 */

import { useState } from "react";
import * as echoApi from "@/api/echo";
import * as healthApi from "@/api/health";
import { ApiError } from "@/api/client";

export default function EchoLabPage() {
  // 三个教学接口各存一份结果；共用一个 error 顶部告警
  const [message, setMessage] = useState("你好，全栈");
  const [times, setTimes] = useState(3);
  const [result, setResult] = useState(null);
  const [hello, setHello] = useState(null);
  const [health, setHealth] = useState(null);
  // busy 不是布尔而是字符串：null=空闲，"echo"/"hello"/"health" 标记当前是哪个请求在跑，
  // 据此禁用全部按钮并只在对应按钮上转 spinner
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);

  const runEcho = async (e) => {
    e.preventDefault();
    setBusy("echo");
    setError(null);
    try {
      setResult(await echoApi.echo({ message, times }));
    } catch (err) {
      setResult(null);
      // 422：把 client.js 解析好的 {字段: 信息} 拼成一句话展示，直观对照后端 Pydantic 报错
      if (err instanceof ApiError && err.code === "validation_error" && err.fieldErrors) {
        setError(`参数校验失败：${Object.entries(err.fieldErrors).map(([k, v]) => `${k} ${v}`).join("；")}`);
      } else if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("请求失败");
      }
    } finally {
      setBusy(null);
    }
  };

  const runHello = async () => {
    setBusy("hello");
    setError(null);
    try {
      setHello(await echoApi.hello());
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "请求失败");
    } finally {
      setBusy(null);
    }
  };

  const runHealth = async () => {
    setBusy("health");
    setError(null);
    try {
      setHealth(await healthApi.health());
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "请求失败");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">接口演练</h1>
          <p className="page-subtitle">
            第 1 周教学接口：体验 Pydantic 入参校验（试试把 message 清空、times 改成 11 → 422）、
            request_id 链路与健康检查。
          </p>
        </div>
      </div>

      {error && <div className="alert alert-error" style={{ marginBottom: 16 }}>{error}</div>}

      <div className="lab-grid">
        <section className="card lab-card">
          <h2 className="lab-title">POST /echo</h2>
          <p className="muted text-sm">后端把 message 重复 times 次（1~10），并带回 request_id。</p>
          <form onSubmit={runEcho}>
            <label className="field">
              <span className="field-label">message</span>
              <input className="input" value={message} maxLength={1000}
                onChange={(e) => setMessage(e.target.value)} />
            </label>
            <label className="field">
              <span className="field-label">times（1~10）</span>
              <input className="input" type="number" min={1} max={10} value={times}
                onChange={(e) => setTimes(Number(e.target.value))} />
            </label>
            <button type="submit" className="btn btn-primary" disabled={busy !== null}>
              {busy === "echo" && <span className="spinner" />}
              发送
            </button>
          </form>
          {result && (
            <div className="lab-result">
              <div className="muted text-sm">reply</div>
              <div className="lab-reply">{result.reply}</div>
              <div className="muted text-sm">
                request_id: <span className="mono">{result.request_id}</span>
              </div>
            </div>
          )}
        </section>

        <section className="card lab-card">
          <h2 className="lab-title">GET /hello</h2>
          <p className="muted text-sm">最简单的 Depends 注入示例：后端没有 X-Request-Id 头时自动生成 uuid。</p>
          <button type="button" className="btn btn-secondary" onClick={() => void runHello()}
            disabled={busy !== null}>
            {busy === "hello" && <span className="spinner" />}
            调用 /hello
          </button>
          {hello && (
            <div className="lab-result">
              <div className="lab-reply">{hello.say}</div>
              <div className="muted text-sm">
                request_id: <span className="mono">{hello.request_id}</span>
              </div>
            </div>
          )}

          <h2 className="lab-title" style={{ marginTop: 28 }}>GET /health</h2>
          <p className="muted text-sm">健康检查；第 12 周部署时会扩展为 DB / Redis / LLM 依赖探针。</p>
          <button type="button" className="btn btn-secondary" onClick={() => void runHealth()}
            disabled={busy !== null}>
            {busy === "health" && <span className="spinner" />}
            检查后端
          </button>
          {health && (
            <div className="lab-result">
              <span className="badge badge-success">{health.status}</span>
              <div className="muted text-sm" style={{ marginTop: 8 }}>
                environment: <span className="mono">{health.environment}</span>
                <br />
                request_id: <span className="mono">{health.request_id}</span>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
