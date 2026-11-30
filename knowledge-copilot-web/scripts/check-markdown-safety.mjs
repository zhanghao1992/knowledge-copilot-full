/**
 * Markdown 渲染安全回归（npm run check:markdown）。
 *
 * 背景：模型输出是不可信数据，src/components/Markdown.jsx 用 react-markdown
 * 渲染富文本，安全全靠它的默认行为（不挂 rehype-raw、不覆盖 urlTransform）。
 * 默认行为一旦被某次「升级/优化」改掉，就是存储型 XSS（课程坑 7），所以这里
 * 仿照 check-sse-protocol.mjs，把关键安全断言固化成离线脚本并进 CI：
 *
 *   1. Markdown 里夹带的原生 HTML 只能变成【可见纯文本】，不能变成真元素；
 *   2. javascript: 伪协议链接必须被 urlTransform 剥掉；
 *   3. 正常语法（粗体/列表/代码块/流式半成品）照常渲染，保证「安全」不是靠
 *      一刀切转义所有内容换来的；
 *   4. 外链带 target=_blank + rel=noopener（组件里的 components 映射不被改丢）。
 *
 * 用 react-dom/server 渲染成静态 HTML 字符串做断言，不需要浏览器、不需要网络。
 */

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReactMarkdown from "react-markdown";

// 与 src/components/Markdown.jsx 保持同一套 components 映射。
// 这里不能直接 import .jsx（node 不编译 JSX），所以用 createElement 复刻；
// 若组件加了新的安全相关映射，记得同步到这里。
function render(md) {
  return renderToStaticMarkup(
    createElement(
      ReactMarkdown,
      {
        components: {
          a: ({ node: _node, children, href, ...rest }) =>
            createElement(
              "a",
              { href, target: "_blank", rel: "noopener noreferrer", ...rest },
              children,
            ),
        },
      },
      md,
    ),
  );
}

const checks = [];
const check = (name, ok, detail = "") => {
  checks.push({ name, ok, detail });
};

// 1) 原生 HTML 注入：最典型的提示注入落地形态，必须只作为文本显示
{
  const html = render("正文\n\n<img src=x onerror=alert(1)><script>alert(2)</script>");
  check(
    "原生 HTML 不变成真元素（无 <img>/<script> 标签）",
    !/<img\b/.test(html) && !/<script\b/.test(html),
    html,
  );
  // 标签尖括号应被转义成 &lt; 之类，即用户能「看见」这段恶意源码
  check("尖括号被转义为文本", html.includes("&lt;img") || html.includes("&lt;script"), html);
}

// 2) 伪协议链接：默认 urlTransform 应丢弃 javascript:
{
  const html = render("[点我](javascript:alert(1))");
  check("javascript: 伪协议不出现在 href", !/href="javascript:/.test(html), html);
}

// 3) 正常 Markdown 语法不能被误杀
{
  const bold = render("这是 **加粗** 文本");
  check("粗体正常渲染", bold.includes("<strong>加粗</strong>"), bold);

  const list = render("- 第一项\n- 第二项");
  check("列表正常渲染", list.includes("<li>第一项</li>") && list.includes("<li>第二项</li>"), list);

  const code = render("```python\nprint(1)\n```");
  check("代码块正常渲染且代码文本可见", code.includes("print(1)") && code.includes("<pre>"), code);
}

// 4) 流式半成品（token 可能在任意语法边界断开）不允许抛错
{
  let partial = "";
  const stream = "# 标题\n\n- 列表项\n\n```py\nprint('hi')\n".split("");
  let threw = null;
  for (const ch of stream) {
    partial += ch;
    try {
      render(partial);
    } catch (err) {
      threw = err;
      break;
    }
  }
  check("逐字符渲染流式半成品全程不抛错", threw === null, threw?.message ?? "");
}

// 5) 外链安全属性
{
  const html = render("[官网](https://example.com)");
  check(
    "外链带 target=_blank 与 rel=noopener noreferrer",
    html.includes('target="_blank"') && html.includes('rel="noopener noreferrer"'),
    html,
  );
}

// 汇总输出
let failed = 0;
for (const c of checks) {
  console.log(`${c.ok ? "✅" : "❌"} ${c.name}`);
  if (!c.ok) {
    failed++;
    if (c.detail) console.log(`   实际输出：${c.detail.slice(0, 300)}`);
  }
}

console.log(`\nMarkdown 安全回归：${checks.length - failed}/${checks.length} 通过`);
process.exit(failed === 0 ? 0 : 1);
