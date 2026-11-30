/**
 * 模型输出的安全 Markdown 渲染（W10 选做尾巴，收口在通用组件层）。
 *
 * 位置：components/ 通用展示组件，供 StreamPage（流式气泡）与 Chat/Rag/Graph
 * 三个一次性答案页复用——任何来自 LLM 的富文本都只走这一个出口，
 * 安全策略不用在每个页面重复保证。
 *
 * 为什么用 react-markdown 而不是自己 innerHTML：
 * 模型输出是不可信数据（可能被文档里的提示注入污染，例如让它回一段
 * `<img onerror=...>`）。react-markdown 走「Markdown → hast 语法树 → React 元素」，
 * 全程不碰 innerHTML：
 *   1. 默认安全：Markdown 里夹的原生 HTML 会被转成【纯文本节点】原样显示，
 *      只有显式加 rehype-raw 插件才会解析成真元素——本项目故意不装它
 *          （课程坑 7：rehype-raw + 模型输出 = 存储型 XSS）；
 *   2. 链接协议默认过 urlTransform 白名单，javascript: 这类伪协议会被剥掉，
 *      我们不覆盖这个默认值，只补 target/rel；
 *   3. 最终仍是 React 元素渲染，文本部分照常被 React 转义。
 *
 * 流式权衡：react-markdown 每次渲染都对【整段】文本同步重新解析（没有增量解析）。
 * SSE 逐 token 到达时等于每帧重 parse 一遍全文；unified 管线是纯 CPU 同步操作，
 * 对日常几百~几千字的回答是亚毫秒~毫秒级，且 React diff 只改变化的文本节点，
 * 学习项目可接受。若将来回答长到明显掉帧，正解是「流式中显示纯文本、done 后
 * 再渲染 Markdown」或上游加增量解析器，而不是引入 HTML 注入面。
 */

import { memo } from "react";
import ReactMarkdown from "react-markdown";

/**
 * @param {Object} props
 * @param {string} props.content  Markdown 原文（只能传 LLM 输出等不可信文本）
 * @param {string} [props.className]  追加到外层 .md-body 的类名
 */
function Markdown({ content, className = "" }) {
  return (
    <div className={`md-body ${className}`.trim()}>
      <ReactMarkdown
        // components 是「语法树节点 → React 元素」的映射表，
        // 只做样式/行为收口，不改写文本内容（不改写就没有新的注入面）。
        components={{
          // 外链统一新标签打开；rel=noopener 防止新页面通过 window.opener 反向操控本页
          a: ({ node: _node, children, href, ...rest }) => (
            <a href={href} target="_blank" rel="noopener noreferrer" {...rest}>
              {children}
            </a>
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}

// 按 props 浅比较跳过重渲染：流式页每帧都有大量状态更新（事件诊断、工具时间线），
// content 没变时整棵 Markdown 树不该重新解析。memo 挡不住 content 真变（每 token 必变），
// 挡的是同内容下的无关重渲染。
export default memo(Markdown);
