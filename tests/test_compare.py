import json

import pytest

from backend.evaluations import compare


@pytest.fixture(scope="module")
def report():
    return compare.build_report()


def test_corpora_use_full_document_sets_and_exclude_unpublished():
    cases = compare.load_cases_corpus()
    scenarios = compare.load_scenario_corpus()

    assert len(cases["documents"]) == 10
    assert len(cases["examples"]) == 17
    assert cases["unpublished_excluded"] == 2
    assert len(scenarios["documents"]) == 43
    assert len(scenarios["examples"]) == 220

    questions = {document["question"] for document in cases["documents"]}
    assert "企业售后专属折扣码是什么" not in questions
    assert "企业配送专属口令在哪查看" not in questions
    for document in [*cases["documents"], *scenarios["documents"]]:
        assert document["score"] == 5
    for corpus in (cases, scenarios):
        ids = [document["id"] for document in corpus["documents"]]
        assert len(ids) == len(set(ids))
        assert all(ids)


def test_lexical_bm25_uses_positive_scores_in_descending_order():
    documents = compare.load_cases_corpus()["documents"]
    query = "电子发票在哪里下载？"
    hits = compare.lexical_rank(query, documents)
    scores = compare.bm25_scores(query, documents)

    assert hits[0]["question"] == "电子发票在哪里下载？"
    values = [scores[document["id"]] for document in hits]
    assert all(value > 0 for value in values)
    assert values == sorted(values, reverse=True)


def test_production_hybrid_filters_unknown_models_while_lexical_does_not():
    documents = compare.load_cases_corpus()["documents"]
    query = "X9 车载支架适配宽度"

    assert compare.lexical_rank(query, documents)
    assert compare.hybrid_rank(query, documents) == []


def test_multi_turn_cases_reuse_context_resolution():
    corpus = compare.load_scenario_corpus()
    follow_ups = [case for case in corpus["examples"] if case["group"] == "连续追问"]

    assert len(follow_ups) == 20
    for case in follow_ups:
        resolution = compare.resolve_example(case)
        assert not resolution.ambiguous
        assert resolution.query.startswith(case["turns"][0].split()[0].casefold())
    for case in (follow_ups[0], follow_ups[-1]):
        resolution = compare.resolve_example(case)
        hits = compare.hybrid_rank(resolution.query, corpus["documents"])
        assert hits[0]["question"] == case["target"]


def test_ambiguous_follow_up_is_a_miss_for_both_rankers():
    documents = compare.load_cases_corpus()["documents"]
    example = {
        "index": 0,
        "group": "ambiguous",
        "case": "多个型号",
        "turns": ("X1和X2哪个好", "好的", "这个多宽"),
        "target": "X1 车载支架适配宽度",
    }

    assert compare.resolve_example(example).ambiguous
    row = compare.evaluate_examples([example], documents)[0]
    for name in compare.RANKERS:
        assert row[name]["hits"] == []
        assert row[name]["rank"] == 0


def test_ratio_returns_none_when_the_denominator_is_empty():
    assert compare._ratio(0, 0) is None
    assert compare._ratio(1, 2) == 0.5


def test_metrics_use_none_for_empty_denominators(report):
    for corpus in report["corpora"].values():
        assert len(corpus["sha256"]) == 64
        int(corpus["sha256"], 16)
        for name in compare.RANKERS:
            block = corpus["metrics"][name]
            assert block["positives"] + block["negatives"] == corpus["queries"]
            for key in ("top1", "recall_at_5", "mrr", "no_hit_accuracy"):
                assert block[key] is not None
        for group in corpus["groups"].values():
            for name in compare.RANKERS:
                block = group["metrics"][name]
                positive_keys = ("top1", "recall_at_5", "mrr")
                if block["positives"]:
                    for key in positive_keys:
                        assert block[key] is not None
                else:
                    for key in positive_keys:
                        assert block[key] is None
                if block["negatives"]:
                    assert block["no_hit_accuracy"] is not None
                else:
                    assert block["no_hit_accuracy"] is None

    negatives_only = report["corpora"]["scenarios"]["groups"]["无答案拒答"]
    assert negatives_only["positives"] == 0
    assert negatives_only["negatives"] == 14
    for name in compare.RANKERS:
        block = negatives_only["metrics"][name]
        assert block["top1"] is None
        assert block["recall_at_5"] is None
        assert block["mrr"] is None
        assert block["no_hit_accuracy"] is not None

    positives_only = report["corpora"]["scenarios"]["groups"]["单轮商品属性"]
    assert positives_only["negatives"] == 0
    for name in compare.RANKERS:
        block = positives_only["metrics"][name]
        assert block["top1"] is not None
        assert block["no_hit_accuracy"] is None


def test_rank_changes_report_counts_and_indices(report):
    for corpus in report["corpora"].values():
        changes = corpus["changes"]
        assert changes["baseline"] == compare.LEXICAL
        assert changes["candidate"] == "hybrid"
        assert changes["improved"] + changes["declined"] + changes["unchanged"] == corpus["queries"]
        assert changes["changed_indices"] == sorted(
            changes["improved_indices"] + changes["declined_indices"]
        )
        assert len(changes["changed_examples"]) == changes["improved"] + changes["declined"]
        assert all(item["direction"] != "unchanged" for item in changes["changed_examples"])


def test_changes_treat_hybrid_as_a_mixed_improvement_over_lexical():
    rows = [
        {
            "index": 0,
            "group": "混合",
            "case": "正例提升",
            "target": "X1 车载支架适配宽度",
            "query": "X1 宽度",
            "ambiguous": False,
            compare.LEXICAL: {"hits": [{"id": "a"}, {"id": "b"}, {"id": "c"}], "rank": 3},
            "hybrid": {"hits": [{"id": "a"}], "rank": 1},
        },
        {
            "index": 1,
            "group": "混合",
            "case": "负例提升",
            "target": None,
            "query": "无关问题",
            "ambiguous": False,
            compare.LEXICAL: {"hits": [{"id": "a"}], "rank": 0},
            "hybrid": {"hits": [], "rank": 0},
        },
    ]

    changes = compare._changes(rows)

    assert changes["baseline"] == compare.LEXICAL
    assert changes["candidate"] == "hybrid"
    assert changes["improved"] == 2
    assert changes["declined"] == 0
    assert changes["unchanged"] == 0
    assert changes["changed_indices"] == [0, 1]
    assert [item["kind"] for item in changes["changed_examples"]] == ["positive", "negative"]
    assert all(item["direction"] == "improved" for item in changes["changed_examples"])


def test_overall_merges_both_corpora_without_averaging_group_ratios(report):
    overall = report["overall"]
    corpora = report["corpora"].values()

    assert overall["positives"] + overall["negatives"] == 237
    assert overall["positives"] == sum(corpus["positives"] for corpus in corpora)
    assert overall["negatives"] == sum(corpus["negatives"] for corpus in corpora)
    for name in compare.RANKERS:
        block = overall["metrics"][name]
        assert block["positives"] == overall["positives"]
        assert block["negatives"] == overall["negatives"]
        assert block["positives"] + block["negatives"] == 237
        assert block["top1"] is not None
        assert block["no_hit_accuracy"] is not None
        expected_top1 = sum(
            corpus["metrics"][name]["top1"] * corpus["positives"]
            for corpus in report["corpora"].values()
        ) / overall["positives"]
        assert block["top1"] == pytest.approx(expected_top1)

    assert set(overall["changes"]) == {"improved", "declined", "unchanged"}
    assert "changed_examples" not in overall["changes"]
    assert sum(overall["changes"].values()) == 237
    for name in compare.RANKERS:
        assert overall["latency_ms"][name]["samples"] <= 237


def test_cli_writes_a_json_report_without_side_effects(tmp_path, monkeypatch):
    monkeypatch.setattr(compare, "build_report", lambda: {"mode": "offline"})
    output = tmp_path / "compare.json"

    assert compare.main(["--output", str(output)]) == 0
    assert json.loads(output.read_text(encoding="utf8")) == {"mode": "offline"}
