#!/usr/bin/env node
/**
 * 第 10 周 SSE 分帧回归脚本（零依赖，直接 import 生产代码）。
 *
 *   node scripts/check-sse-protocol.mjs
 *
 * 为什么值得固化成脚本：半包/粘包只在网络 chunk 恰好切在事件中间时暴露，
 * 手工点页面很难复现。这里用「同一条流按 1~999 字节任意切块」穷举模拟，
 * 断言无论怎么切，解析出的事件序列与文本都完全一致。
 * 对应课程 §4「制造半包：人为切碎响应块，验证 buffer 拼接不出错」。
 */

import assert from "node:assert/strict";
import { parseSseFrame, splitSseBuffer } from "../src/api/sseProtocol.js";

const stream = [
  'event: meta\ndata: {"thread_id":"u1:abc","model":"m"}\n\n',
  'event: token\ndata: {"delta":"你"}\n\n',
  'event: token\ndata: {"delta":"好"}\n\n',
  'event: tool\ndata: {"node":"agent","status":"running","iteration":1}\n\n',
  'event: error\ndata: {"code":"UPSTREAM_TIMEOUT","message":"模型超时"}\n\n',
  'event: done\ndata: {"finish_reason":"stop","usage":{"prompt_tokens":10}}\n\n',
].join("");

function replay(chunkSize) {
  const frames = [];
  let buffer = "";
  for (let i = 0; i < stream.length; i += chunkSize) {
    buffer += stream.slice(i, i + chunkSize);
    const { frames: parsed, rest } = splitSseBuffer(buffer);
    buffer = rest;
    frames.push(...parsed);
  }
  assert.equal(buffer, "", "正常结束的流不应留下残包");
  return frames;
}

let passed = 0;
for (const size of [1, 2, 3, 5, 7, 11, 13, 29, 64, 127, 999]) {
  const frames = replay(size);
  assert.deepEqual(
    frames.map((f) => f.event),
    ["meta", "token", "token", "tool", "error", "done"],
    `chunkSize=${size} 事件序列不一致`,
  );
  assert.equal(
    frames.filter((f) => f.event === "token").map((f) => f.data.delta).join(""),
    "你好",
    `chunkSize=${size} 丢字或重复`,
  );
  assert.equal(frames[0].data.thread_id, "u1:abc");
  assert.equal(frames.at(-1).data.usage.prompt_tokens, 10);
  passed += 1;
}

// 半包：事件名和 JSON 都被切断，下一块补齐后才解析出一帧
const half = splitSseBuffer('event: tok');
assert.equal(half.frames.length, 0);
assert.equal(half.rest, "event: tok");
const joined = splitSseBuffer(`${half.rest}en\ndata: {"delta":"拼"}\n\n`);
assert.equal(joined.frames.length, 1);
assert.equal(joined.frames[0].data.delta, "拼");
passed += 1;

// 协议兼容：CRLF、注释心跳、多行 data
assert.equal(splitSseBuffer('event: token\r\ndata: {"delta":"A"}\r\n\r\n').frames[0].data.delta, "A");
assert.equal(parseSseFrame(': ping\nevent: token\ndata: {"delta":"B"}').data.delta, "B");
assert.equal(parseSseFrame('event: x\ndata: {"a":\ndata: 1}').data.a, 1);
assert.equal(parseSseFrame('event: x\ndata: {坏JSON'), null, "坏帧不能抛错打断整条流");
passed += 1;

console.log(`SSE 分帧回归通过：${passed} 组（含 11 种切块大小、半包补齐、协议兼容）`);
