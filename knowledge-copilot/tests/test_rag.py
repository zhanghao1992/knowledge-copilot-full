"""第 6 周 RAG 链路测试：离线索引、在线检索增强、属主隔离、边界。

全部用 FakeEmbeddingClient + InMemoryVectorStore + FakeLLMClient，
不打网络、不加载 torch/Chroma（语义质量靠人工对照实验，见 WEEK6-NOTES）。
"""


from tests.test_auth import auth_header

# 真实多样的手册文本（约 1500 字）：含多个主题段落，结构化切块会切成多块。
# 注意不能用「同一句重复 N 遍」——高度重复文本的 BM25 词频饱和、IDF 塌陷，
# 分数只有 0.7（真实文档不会这样），W7 共识门控下关键词一路会合理地判它无词面命中。
LONG_TEXT = """\
# 年假制度
入职满一年的员工每年享有十二天带薪年假。年假应在当年内休完，
因工作原因未休完的经主管批准可顺延至次年三月底。年假可以拆开申请，
每次最少以半天为单位。休年假须提前五个工作日在系统提交，由直属主管审批。
新入职员工按当年剩余在职月份折算年假天数，折算后不足半天的部分不计。
年假期间工资照发，公司另外给予每天五十元的餐补。未休年假不折现，
离职时未休完的年假原则上应在离职前休完，特殊情况由人事部门审批处理。

## 请假流程
所有请假均通过 OA 系统发起，病假需提供医院证明，事假为无薪假期。
三天以内的请假由直属主管审批，超过三天需部门经理审批。
紧急情况可先电话报备，事后一个工作日内补办手续。

## 考勤与加班
标准工作时间为每周五天、每天八小时。加班须提前申请并获得批准，
未经批准的延时不计加班。调休应在三个月内使用完毕，逾期作废。
连续加班满四小时可报销一餐工作餐，标准不超过三十元。
每月迟到累计三次以内不扣薪，超过三次按事假处理。
"""


def make_doc(client, headers, title="t", content="c"):
    return client.post(
        "/api/v1/documents",
        headers=headers,
        json={"title": title, "content": content},
    )


def test_document_created_is_indexed_and_status_ready(rag_llm):
    client, _ = rag_llm
    headers = auth_header(client, email="a@x.com")
    r = make_doc(client, headers, title="年假制度", content=LONG_TEXT)
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "ready"
    # 长文被切成多个块写进向量库
    assert len(client.vector_store._docs[body["id"]]["chunks"]) > 1


def test_empty_content_document_ready_with_zero_chunks(rag_llm):
    client, _ = rag_llm
    headers = auth_header(client, email="a@x.com")
    r = make_doc(client, headers, content="   ")
    assert r.status_code == 201
    assert r.json()["status"] == "ready"
    assert client.vector_store._docs[r.json()["id"]]["chunks"] == []


def test_ask_requires_auth(client):
    r = client.post("/api/v1/rag/ask", json={"question": "年假几天"})
    assert r.status_code == 401


def test_ask_retrieves_and_grounds_in_own_documents(rag_llm):
    client, llm = rag_llm
    headers = auth_header(client, email="a@x.com")
    make_doc(client, headers, title="年假制度", content=LONG_TEXT)

    r = client.post(
        "/api/v1/rag/ask", headers=headers, json={"question": "年假有几天？"}
    )
    assert r.status_code == 200
    body = r.json()
    # W7 父子分块 + 共识门控：年假问题只命中年假那一节（无关的请假/考勤节被滤掉）；
    # hit_count 是门控后的候选块数，不再是 W6 的固定 top_k=4
    assert body["hit_count"] >= 1
    assert body["sources"]
    assert body["sources"][0]["title"] == "年假制度"

    # 发给 LLM 的 system prompt 里必须真的带了检索片段（这就是"增强"）
    system_msg = llm.calls[-1][0]["content"]
    assert "参考片段" in system_msg
    assert "年假" in system_msg
    # 低温：RAG 要忠实
    assert llm.calls  # 至少调用一次


def test_ask_owner_isolation_cannot_see_other_users_chunks(rag_llm):
    """隔离实验：B 的文档块绝不能被 A 的检索命中。"""
    client, _ = rag_llm
    a = auth_header(client, email="a@x.com")
    b = auth_header(client, email="b@x.com")
    make_doc(client, b, title="B 的机密", content="黑曜石项目预算为一百万的机密预算文档")

    r = client.post("/api/v1/rag/ask", headers=a, json={"question": "项目预算是多少"})
    assert r.status_code == 200
    body = r.json()
    assert body["hit_count"] == 0
    assert body["sources"] == []
    assert body["answer"] == "根据现有资料无法回答"  # A 无文档：直接拒答，不调模型


def test_reindex_is_idempotent_after_content_patch(rag_llm):
    """改正文后重新索引：旧块先删后插，不残留、不翻倍。"""
    client, _ = rag_llm
    headers = auth_header(client, email="a@x.com")
    doc = make_doc(client, headers, content=LONG_TEXT).json()

    r = client.patch(
        f"/api/v1/documents/{doc['id']}",
        headers=headers,
        json={"content": "完全不同的新制度内容，关于差旅报销的规定说明" * 10},
    )
    assert r.status_code == 200
    # 向量库里该文档仍是一份（块被替换而不是追加）
    assert len(client.vector_store._docs) == 1
    second = client.vector_store._docs[doc["id"]]["chunks"]
    assert len(second) >= 1
    # 块序号从 0 连续编号（旧的高 idx 已随 delete 清掉）
    idxs = [idx for idx, _text, _emb, _meta in second]
    assert idxs == list(range(len(second)))


def test_delete_document_removes_vectors(rag_llm):
    client, _ = rag_llm
    headers = auth_header(client, email="a@x.com")
    doc = make_doc(client, headers, content=LONG_TEXT).json()
    assert doc["id"] in client.vector_store._docs

    r = client.delete(f"/api/v1/documents/{doc['id']}", headers=headers)
    assert r.status_code == 204
    assert doc["id"] not in client.vector_store._docs  # 无孤儿向量


def test_rag_uses_low_temperature(rag_llm):
    """抗幻觉三件套之一：RAG 调用必须低温（0.1），减少自由发挥。"""
    client, llm = rag_llm
    headers = auth_header(client, email="a@x.com")
    make_doc(client, headers, content=LONG_TEXT)

    client.post(
        "/api/v1/rag/ask", headers=headers, json={"question": "年假几天？"}
    )
    assert llm.last_temperature == 0.1
