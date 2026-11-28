"""第 11 周：eval 进 CI 的门禁逻辑离线测试（不加载 bge 模型、零费用）。

跑真实 eval 需要下载 embedding 模型，CI 的 retrieval-eval job 才做那件事；
这里只钉住「基线怎么比、什么时候判 fail」这个纯函数，秒级且确定性。
"""

import json

import pytest

from scripts import eval_rag
from scripts.eval_rag import (
    DEFAULT_TOLERANCE,
    compare_with_baseline,
    parse_args,
    write_report,
)

BASELINE = [
    {"config": "vector", "n": 12, "recall@4": 1.0, "mrr": 1.0},
    {"config": "hybrid", "n": 12, "recall@4": 0.9, "mrr": 0.8},
    {"config": "hybrid+rerank", "n": "-", "recall@4": "(未启用)", "mrr": "(未启用)"},
]


def _rows(vector_recall=1.0, hybrid_recall=0.9, hybrid_mrr=0.8):
    return [
        {"config": "vector", "n": 12, "recall@4": vector_recall, "mrr": 1.0},
        {"config": "hybrid", "n": 12, "recall@4": hybrid_recall, "mrr": hybrid_mrr},
        {"config": "hybrid+rerank", "n": "-", "recall@4": "(未启用)", "mrr": "…"},
    ]


def test_equal_metrics_pass() -> None:
    assert compare_with_baseline(_rows(), BASELINE) == []


def test_placeholder_rows_are_skipped_not_counted_as_zero() -> None:
    """rerank 未启用时该行是占位字符串，不能当成 0 分把 CI 刷红。"""
    assert compare_with_baseline(_rows(), BASELINE) == []


def test_regression_beyond_tolerance_fails() -> None:
    violations = compare_with_baseline(_rows(hybrid_recall=0.8), BASELINE)
    assert len(violations) == 1
    assert "hybrid.recall@4" in violations[0]
    assert "掉分" in violations[0]


def test_small_dip_within_tolerance_passes() -> None:
    assert compare_with_baseline(_rows(hybrid_recall=0.89), BASELINE, 0.02) == []


def test_both_metrics_are_checked() -> None:
    violations = compare_with_baseline(_rows(hybrid_recall=0.5, hybrid_mrr=0.4), BASELINE)
    assert len(violations) == 2


def test_missing_config_is_a_violation() -> None:
    rows = [r for r in _rows() if r["config"] != "hybrid"]
    violations = compare_with_baseline(rows, BASELINE)
    assert any("缺少配置 hybrid" in v for v in violations)


def test_non_numeric_current_metric_is_a_violation() -> None:
    """「干脆不跑某个配置」也过不了门禁。"""
    rows = _rows()
    rows[1]["recall@4"] = None
    violations = compare_with_baseline(rows, BASELINE)
    assert any("本次不可计分" in v for v in violations)


def test_extra_config_in_current_does_not_fail() -> None:
    rows = _rows() + [{"config": "new-experiment", "recall@4": 0.1, "mrr": 0.1}]
    assert compare_with_baseline(rows, BASELINE) == []


def test_report_is_dated_and_contains_metrics(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(eval_rag, "REPORTS", tmp_path / "reports")
    path = write_report(_rows(), {"cases": 17, "noisy_unanswerable": []})
    assert path.parent == tmp_path / "reports"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["cases"] == 17
    assert payload["metrics"][0]["config"] == "vector"
    assert payload["date"] in path.name


def test_parse_args_defaults(monkeypatch) -> None:
    monkeypatch.setattr("sys.argv", ["eval_rag"])
    args = parse_args()
    assert not args.check_baseline
    assert not args.update_baseline
    assert args.tolerance == pytest.approx(DEFAULT_TOLERANCE)
