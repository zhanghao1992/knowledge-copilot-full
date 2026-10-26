"""第 6 周练习：embedding 几何直觉验证（含两对近义句）。

验证的学习结论：embedding 模型把一句话变成一个高维向量（本模型 512 维），
语义相近的句子向量方向也相近——用余弦相似度（-1~1，越接近 1 越相似）
就能做「不看字面重合、只看意思」的语义匹配，这正是 RAG 向量检索的底座。
脚本里同时放近义句对和无关句对做对照，最后再做一次最小可用的最近邻检索。

跑法（在项目根目录 knowledge-copilot/；模型缓存在项目内 .hf-cache，走 hf-mirror）：
    export UV_CACHE_DIR="$PWD/.uv-cache"
    HF_HOME="$PWD/.hf-cache" HF_ENDPOINT=https://hf-mirror.com \
    uv run python scripts/week6_embedding_demo.py
    # 若提示 ModuleNotFoundError: app 之外的包缺失，确认依赖已随 uv sync 安装。

怎样算实验通过：
- 两对近义句的余弦分明显高于三对无关句（近义通常 >0.6，无关通常 <0.4）；
- query「账号密码找回流程」的最近邻前两名是两句密码相关的话，
  即使 query 与它们没有任何一个完全相同的词。
"""

from sentence_transformers import SentenceTransformer, util

# 6 句话故意两两分组：0/1、2/3 是「换个说法的同一件事」，其余互不相干
SENTENCES = [
    "我忘记密码了怎么办",
    "如何重置登录密码",          # 与 1 近义，用词不同
    "公司年假一年有几天",
    "带薪休假的天数怎么规定",     # 与 3 近义
    "Python 里怎么读取一个文件",
    "今天晚饭吃什么",
]


def main() -> None:
    """编码全部句子 → 打印句对余弦分 → 用一句 query 演示最近邻检索。"""
    # bge-small-zh-v1.5：开源中文向量小模型，CPU 也能秒级跑完，适合课堂演示
    model = SentenceTransformer("BAAI/bge-small-zh-v1.5")
    # normalize_embeddings=True：向量归一化后，点积就等于余弦相似度，
    # 分数落在 -1~1，语义越相近越接近 1，比较大小更直观
    emb = model.encode(SENTENCES, normalize_embeddings=True)
    # cos_sim 算出 6×6 的相似度矩阵；cos[i][j] 就是第 i、j 两句的余弦分
    cos = util.cos_sim(emb, emb)

    # 对照设计：前两对期望「高分」，后三对期望「低分」，一眼看出向量是否懂语义
    pairs = [
        (0, 1, "忘记密码 vs 重置密码（近义，用词不同）"),
        (2, 3, "年假几天 vs 休假天数规定（近义）"),
        (0, 5, "忘记密码 vs 晚饭吃什么（无关）"),
        (2, 4, "年假 vs 读文件（无关）"),
        (1, 3, "重置密码 vs 休假（无关）"),
    ]
    # emb.shape 形如 (6, 512)：6 句话各一个 512 维向量
    print("句向量维度：", emb.shape[1])
    for i, j, label in pairs:
        # .item() 把单元素张量转成普通 Python 浮点数；:.4f 保留四位小数
        print(f"{cos[i][j].item():.4f}  {label}")

    # 语义检索小实验：拿"密码找回"当 query，看最近邻。
    # 这就是 RAG 检索的最小原型：问题向量化 → 与库中向量算相似度 → 排序取 top-k。
    query = model.encode(["账号密码找回流程"], normalize_embeddings=True)
    scores = util.cos_sim(query, emb)[0]          # query 对 6 句话的 6 个分数
    order = scores.argsort(descending=True)       # 按分数从高到低排序，得到句子下标
    print("\nquery=账号密码找回流程 的最近邻排序：")
    for idx in order[:3]:                          # top-3：真实检索里 top_k 通常取 3~5
        print(f"  {scores[idx].item():.4f}  {SENTENCES[idx]}")


if __name__ == "__main__":
    main()
