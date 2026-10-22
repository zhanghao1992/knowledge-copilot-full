"""第 6 周练习：embedding 几何直觉验证（含两对近义句）。

跑法（模型缓存在项目内 .hf-cache，走 hf-mirror）：
    HF_HOME="$PWD/.hf-cache" HF_ENDPOINT=https://hf-mirror.com \
    uv run python scripts/week6_embedding_demo.py
"""

from sentence_transformers import SentenceTransformer, util

SENTENCES = [
    "我忘记密码了怎么办",
    "如何重置登录密码",          # 与 1 近义，用词不同
    "公司年假一年有几天",
    "带薪休假的天数怎么规定",     # 与 3 近义
    "Python 里怎么读取一个文件",
    "今天晚饭吃什么",
]


def main() -> None:
    model = SentenceTransformer("BAAI/bge-small-zh-v1.5")
    emb = model.encode(SENTENCES, normalize_embeddings=True)
    cos = util.cos_sim(emb, emb)

    pairs = [
        (0, 1, "忘记密码 vs 重置密码（近义，用词不同）"),
        (2, 3, "年假几天 vs 休假天数规定（近义）"),
        (0, 5, "忘记密码 vs 晚饭吃什么（无关）"),
        (2, 4, "年假 vs 读文件（无关）"),
        (1, 3, "重置密码 vs 休假（无关）"),
    ]
    print("句向量维度：", emb.shape[1])
    for i, j, label in pairs:
        print(f"{cos[i][j].item():.4f}  {label}")

    # 语义检索小实验：拿"密码找回"当 query，看最近邻
    query = model.encode(["账号密码找回流程"], normalize_embeddings=True)
    scores = util.cos_sim(query, emb)[0]
    order = scores.argsort(descending=True)
    print("\nquery=账号密码找回流程 的最近邻排序：")
    for idx in order[:3]:
        print(f"  {scores[idx].item():.4f}  {SENTENCES[idx]}")


if __name__ == "__main__":
    main()
