from unittest.mock import Mock

import numpy as np
import pytest

from backend import config
from backend.app.knowledge import embedding, hybrid
from backend.data import rag
from backend.database import faq_documents, get_engine
from backend.evaluations import compare


def doc(key, question):
    return dict(id=key, question=question, answer="示例", score=5)


def test_rrf_uses_ranks_not_raw_scores():
    scores = hybrid.rrf({1: 99, 2: 1, 3: 0}, {2: 0.9, 3: 0.8})
    assert scores[2] == pytest.approx(1 / 62 + 1 / 61)
    assert scores[1] == pytest.approx(1 / 61)
    assert scores[3] == pytest.approx(1 / 62)


def test_two_channels_can_each_retrieve_without_the_other():
    rows = [doc(1, "保修期限是多久"), doc(2, "商品折扣活动"), doc(3, "配送时间")]
    query = "这东西能保几年"
    assert not hybrid.rank(query, rows, 5)
    assert hybrid.rank(query, rows, 5, dense_scores={1: 0.65, 2: 0.64, 3: 0.2}) == rows[:1]
    assert hybrid.rank("保修期限", rows, 5, dense_scores={1: 0.1, 2: 0.1, 3: 0.1}) == rows[:1]
    assert not hybrid.rank("X9 多宽", [doc(1, "X1 适配宽度")], 5, dense_scores={1: 1})


def test_embedding_scope_and_fallback(tmp_path, monkeypatch):
    account = "test-dual-faq"
    scope = {"conds": [account]}
    monkeypatch.setattr(config, "faq_embedding_dir", tmp_path)
    monkeypatch.setattr(config, "faq_embedding_enabled", True)
    model = Mock()
    monkeypatch.setattr(embedding, "load", lambda folder: model)
    with get_engine().begin() as conn:
        for owner, state, source, question in [
            (account, "approved", "reviewed", "保修期限是多久"),
            (account, "approved", "import", "保修申请流程"),
            (account, "rejected", "reviewed", "不公开"),
            (account, "pending", "reviewed", "未审核"),
            (account + "-other", "approved", "reviewed", "其他账号"),
        ]:
            conn.execute(faq_documents.insert().values(account_id=owner, source=source, status=state,
                         question=question, answer="示例", score=5, created_at=1))
    model.scores.side_effect = lambda query, rows: {row["id"]: 0.99 for row in rows}
    hits = rag._search_mysql_faq("这东西能保几年", scope, reviewed_only=True)
    assert [hit["question"] for hit in hits] == ["保修期限是多久"]
    assert len(model.scores.call_args.args[1]) == 1
    assert len(rag._search_mysql_faq("这东西能保几年", scope)) == 2
    model.scores.side_effect = RuntimeError("encoder unavailable")
    assert rag._search_mysql_faq("保修期限是多久", scope)
    assert rag._search_mysql_faq("这东西能保几年", scope) == []
    model.reset_mock()
    monkeypatch.setattr(embedding, "MAX_DOCUMENTS", 1)
    assert rag._search_mysql_faq("保修申请流程", scope)
    model.scores.assert_not_called()
    monkeypatch.setattr(config, "faq_embedding_enabled", False)
    assert rag._search_mysql_faq("保修期限是多久", scope, reviewed_only=True)
    model.scores.assert_not_called()


def test_cache_is_bounded_and_question_changes_recompute(monkeypatch):
    from collections import OrderedDict
    from threading import Lock

    monkeypatch.setattr(embedding, "MAX_DOCUMENTS", 2)
    encoder = object.__new__(embedding.Encoder)
    encoder.lock = Lock()
    encoder.cache = OrderedDict()
    encoder.encode = Mock(side_effect=lambda texts: np.ones((len(texts), 2)))
    encoder.documents([doc(1, "a"), doc(2, "a")])
    encoder.documents([doc(2, "b"), doc(3, "a")])
    encoder.documents([doc(4, "c")])
    assert [call.args[0] for call in encoder.encode.call_args_list] == [["a"], ["b"], ["c"]]
    assert list(encoder.cache) == ["a", "c"]


def test_comparison_requires_weights_and_keeps_corpora_separate(tmp_path):
    with pytest.raises(SystemExit):
        compare.main(["--embedding", "--model-dir", str(tmp_path / "missing")])
    encoder = Mock()
    encoder.scores.side_effect = lambda query, rows: {row["id"]: 0.0 for row in rows}
    report = compare.build_report(encoder)
    assert len(report["rankers"]) == 4
    assert report["overall"]["positives"] == 218
    assert report["overall"]["negatives"] == 19
    assert report["paraphrases"]["queries"] == 26
    assert report["overall"]["metrics"][compare.DENSE]["recall_at_5"] == 0
    assert sum(report["dual_changes"].values()) == 237


@pytest.mark.skipif(not embedding.DEFAULT_DIR.is_dir(), reason="local BGE weights not installed")
def test_real_cpu_encoder_handles_skus_and_paraphrases():
    encoder = embedding.load(embedding.DEFAULT_DIR)
    rows = [doc(1, "X1 适配宽度"), doc(2, "X2 适配宽度"), doc(3, "保修期限是多久？")]
    scores = encoder.scores("x2 适配宽度", rows)
    assert scores[2] == pytest.approx(1.0)
    assert scores[2] > scores[1]
    query = "这东西能保几年"
    assert hybrid.rank(query, rows, 1, dense_scores=encoder.scores(query, rows)) == rows[2:]
