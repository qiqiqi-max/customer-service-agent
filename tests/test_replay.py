import json
import os

import pytest

from backend.evaluations import replay


def write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def sample(question="问题", required="答案", forbidden=""):
    return {"question": question, "required": required, "forbidden": forbidden}


def file_with(path, *samples):
    return write_json(path, {"version": 1, "samples": list(samples)})


def test_default_fixture_is_six_valid_samples():
    samples = replay.load_samples([replay.DEFAULT_SAMPLES])
    assert len(samples) == 6
    assert len(replay.sample_set_sha256(samples)) == 64
    for item in samples:
        assert replay.check_answer(item["required"], item) == (True, None)
    assert samples[2]["question"] == "商品有质量问题时，退货运费由谁承担？"
    assert samples[2]["forbidden"] == "全部由顾客承担"


def test_multiple_files_merge_and_deduplicate_in_order(tmp_path):
    first = file_with(tmp_path / "first.json", sample("问题一", "答案一"))
    second = file_with(
        tmp_path / "second.json",
        sample("问题一", "答案一"),
        sample("问题二", "答案二"),
    )
    samples = replay.load_samples([first, second])
    assert [item["question"] for item in samples] == ["问题一", "问题二"]
    assert replay.sample_set_sha256(samples) == replay.sample_set_sha256(
        [samples[0], sample("问题二", "答案二")]
    )


def test_same_question_with_different_conditions_is_rejected(tmp_path):
    first = file_with(tmp_path / "first.json", sample("同一问题", "答案一"))
    second = file_with(tmp_path / "second.json", sample("同一问题", "答案二"))
    with pytest.raises(replay.ReplayError, match="different conditions"):
        replay.load_samples([first, second])


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"version": 1},
        {"version": 1, "samples": [], "extra": True},
        {"version": 1, "samples": []},
        {"version": 2, "samples": [sample()]},
        {"version": "1", "samples": [sample()]},
        {"version": True, "samples": [sample()]},
        {"version": 1, "samples": "x"},
        {"version": 1, "samples": [None]},
        {"version": 1, "samples": [{"question": "q", "required": "a"}]},
        {"version": 1, "samples": [{**sample(), "extra": 1}]},
        {"version": 1, "samples": [sample(question="")]},
        {"version": 1, "samples": [sample(question="   ")]},
        {"version": 1, "samples": [sample(question="问" * 501)]},
        {"version": 1, "samples": [sample(required="")]},
        {"version": 1, "samples": [sample(required="答" * 101)]},
        {"version": 1, "samples": [sample(forbidden="禁" * 101)]},
        {"version": 1, "samples": [sample(required="甲乙丙", forbidden="乙")]},
        {"version": 1, "samples": [{**sample(), "required": 1}]},
    ],
)
def test_sample_validation_rejects_malformed_input(tmp_path, payload):
    path = write_json(tmp_path / "sample.json", payload)
    with pytest.raises(replay.ReplayError):
        replay.load_samples([path])


def test_required_and_forbidden_use_nfkc_case_and_whitespace_matching():
    item = sample("问题", "Order Details", "顾客承担")
    assert replay.check_answer("  ＯＲＤＥＲ\n details ", item) == (True, None)
    assert replay.check_answer("order details 顾客 承担", item) == (
        False,
        "forbidden_present",
    )
    assert replay.check_answer("无关内容", item) == (False, "missing_required")
    assert replay.normalize(" Ａ B\n") == "ab"


def test_answers_validation(tmp_path):
    valid = write_json(tmp_path / "answers.json", ["一", "二"])
    assert replay.load_answers(valid) == ["一", "二"]
    invalid = write_json(tmp_path / "invalid.json", {"answers": []})
    with pytest.raises(replay.ReplayError):
        replay.load_answers(invalid)
    mixed = write_json(tmp_path / "mixed.json", ["一", 2])
    with pytest.raises(replay.ReplayError):
        replay.load_answers(mixed)


def test_offline_cli_writes_a_failing_report_without_question_text(tmp_path, capsys):
    samples = file_with(
        tmp_path / "samples.json",
        sample("如何修改发票抬头？", "订单详情", "无法修改"),
        sample("我要退款", "转人工"),
    )
    answers = write_json(tmp_path / "answers.json", ["请进入 订单详情 修改", "请联系人工"])
    output = tmp_path / "report.json"

    code = replay.main([
        "--samples", str(samples),
        "--answers", str(answers),
        "--output", str(output),
    ])

    assert code == 1
    report = json.loads(capsys.readouterr().out)
    assert report == json.loads(output.read_text(encoding="utf-8"))
    assert report["total"] == 2
    assert report["passed"] == 1
    assert report["mode"] == "offline"
    assert report["unavailable_count"] == 0
    assert report["pass_rate"] == 0.5
    assert report["scored_pass_rate"] == 0.5
    assert report["cases"] == [
        {"index": 1, "passed": True, "reason": None},
        {"index": 2, "passed": False, "reason": "missing_required"},
    ]
    assert report["p50_ms"] is None and report["p95_ms"] is None
    assert report["usage"] == {
        "input_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
    }
    assert report["cost_cny"] is None
    text = output.read_text(encoding="utf-8")
    assert "如何修改发票抬头" not in text
    assert "订单详情" not in text
    assert "请联系人工" not in text


def test_offline_cli_does_not_call_live_and_can_pass(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        replay, "_run_live", lambda samples: pytest.fail("live path must stay unused"),
    )
    samples = file_with(tmp_path / "samples.json", sample("问题", "答案", "禁止"))
    answers = write_json(tmp_path / "answers.json", ["答案里没有禁区"])
    code = replay.main(["--samples", str(samples), "--answers", str(answers)])
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["passed"] == report["total"] == 1


def test_offline_answers_must_match_deduplicated_count(tmp_path):
    samples = file_with(tmp_path / "samples.json", sample("问题", "答案"))
    answers = write_json(tmp_path / "answers.json", ["答案", "多余"])
    with pytest.raises(SystemExit) as error:
        replay.main(["--samples", str(samples), "--answers", str(answers)])
    assert error.value.code == 2


def test_mode_is_required_and_mutually_exclusive(tmp_path):
    samples = file_with(tmp_path / "samples.json", sample())
    with pytest.raises(SystemExit):
        replay.main(["--samples", str(samples)])
    answers = write_json(tmp_path / "answers.json", ["答案"])
    with pytest.raises(SystemExit):
        replay.main([
            "--samples", str(samples),
            "--answers", str(answers),
            "--live",
            "--allow-reviewed",
        ])


def test_limit_requires_live_and_stays_between_one_and_thirty(tmp_path):
    samples = file_with(tmp_path / "samples.json", sample())
    answers = write_json(tmp_path / "answers.json", ["答案"])
    with pytest.raises(SystemExit):
        replay.main([
            "--samples", str(samples),
            "--answers", str(answers),
            "--limit", "1",
        ])
    for limit in ("0", "31"):
        with pytest.raises(SystemExit):
            replay.main([
                "--samples", str(samples),
                "--live",
                "--allow-reviewed",
                "--limit", limit,
            ])


def fake_live(samples):
    return {
        "results": [
            {"index": index, "passed": True, "reason": None}
            for index, _ in enumerate(samples, start=1)
        ],
        "latency": [100] * len(samples),
        "input_tokens": 10,
        "output_tokens": 5,
        "cost_cny": 0.001,
    }


def test_live_custom_samples_require_reviewed_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "_run_live", fake_live)
    samples = file_with(tmp_path / "samples.json", sample())
    with pytest.raises(SystemExit) as error:
        replay.main(["--samples", str(samples), "--live"])
    assert error.value.code == 2


def test_live_default_limit_is_six_and_custom_limit_is_honoured(tmp_path, monkeypatch, capsys):
    calls = []

    def recording_live(samples):
        calls.append(len(samples))
        return fake_live(samples)

    monkeypatch.setattr(replay, "_run_live", recording_live)
    many = file_with(
        tmp_path / "many.json",
        *[sample(f"问题{index}", "答案") for index in range(8)],
    )
    loaded = replay.load_samples([many])
    assert replay.main(["--samples", str(many), "--live", "--allow-reviewed"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["total"] == 6
    assert first["sample_set_sha256"] == replay.sample_set_sha256(loaded[:6])

    assert replay.main([
        "--samples", str(many),
        "--live",
        "--allow-reviewed",
        "--limit", "7",
    ]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["total"] == 7
    assert second["sample_set_sha256"] == replay.sample_set_sha256(loaded[:7])
    assert calls == [6, 7]

    assert replay.main(["--live"]) == 0
    assert calls[-1] == 6


def test_live_report_uses_safe_codes_usage_and_saved_failures(tmp_path, monkeypatch, capsys):
    def failing_live(samples):
        assert len(samples) == 1
        return {
            "results": [{"index": 1, "passed": False, "reason": "model_error"}],
            "latency": [120],
            "input_tokens": 30,
            "output_tokens": 7,
            "cost_cny": 0.002,
        }

    monkeypatch.setattr(replay, "_run_live", failing_live)
    samples = file_with(tmp_path / "samples.json", sample("敏感问题", "敏感答案"))
    output = tmp_path / "report.json"
    code = replay.main([
        "--samples", str(samples),
        "--live",
        "--allow-reviewed",
        "--output", str(output),
    ])
    assert code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["cases"] == [
        {"index": 1, "passed": False, "reason": "model_error"},
    ]
    assert report["mode"] == "live"
    assert report["unavailable_count"] == 1
    assert report["pass_rate"] == 0
    assert report["scored_pass_rate"] is None
    assert report["p50_ms"] == report["p95_ms"] == 120
    assert report["usage"] == {
        "input_tokens": 30,
        "output_tokens": 7,
        "total_tokens": 37,
    }
    assert report["cost_cny"] == 0.002
    text = output.read_text(encoding="utf-8")
    assert "敏感问题" not in text and "敏感答案" not in text
    assert "Traceback" not in text and "api_key" not in text.lower()


def test_live_runtime_exception_is_replaced_with_safe_failures(tmp_path, monkeypatch, capsys):
    def exploding_live(samples):
        raise RuntimeError("secret upstream response")

    monkeypatch.setattr(replay, "_run_live", exploding_live)
    samples = file_with(tmp_path / "samples.json", sample("敏感问题", "敏感答案"))
    output = tmp_path / "report.json"
    code = replay.main([
        "--samples", str(samples),
        "--live",
        "--allow-reviewed",
        "--output", str(output),
    ])
    assert code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["cases"] == [
        {"index": 1, "passed": False, "reason": "setup_error"},
    ]
    assert report["unavailable_count"] == 1
    assert report["scored_pass_rate"] is None
    text = output.read_text(encoding="utf-8")
    assert "secret upstream response" not in text
    assert "敏感问题" not in text and "敏感答案" not in text


def test_unavailable_count_and_scored_pass_rate_use_only_safe_reasons():
    results = [
        {"index": 1, "passed": True, "reason": None},
        {"index": 2, "passed": False, "reason": "timeout"},
        {"index": 3, "passed": False, "reason": "model_error"},
        {"index": 4, "passed": False, "reason": "rate_limited"},
        {"index": 5, "passed": False, "reason": "setup_error"},
        {"index": 6, "passed": False, "reason": "missing_required"},
    ]
    report = replay.build_report([sample()], results, mode="live")
    assert report["mode"] == "live"
    assert report["total"] == 6
    assert report["passed"] == 1
    assert report["unavailable_count"] == 4
    assert report["pass_rate"] == round(1 / 6, 6)
    assert report["scored_pass_rate"] == 0.5

    all_unavailable = replay.build_report(
        [sample()],
        [{"index": 1, "passed": False, "reason": "timeout"}],
        mode="offline",
    )
    assert all_unavailable["scored_pass_rate"] is None
    assert all_unavailable["pass_rate"] == 0


def test_live_totals_are_null_when_any_measurement_is_missing():
    totals = replay._run_totals(
        [(120, 10, 5, 0.001), (80, None, 3, 0.002)], 2,
    )
    assert totals["latency"] == [120, 80]
    assert totals["input_tokens"] is None
    assert totals["output_tokens"] == 8
    assert totals["cost_cny"] == pytest.approx(0.003)

    partial = replay._run_totals([(120, 10, 5, 0.001)], 2)
    assert partial["latency"] == []
    assert partial["input_tokens"] is None
    assert partial["output_tokens"] is None
    assert partial["cost_cny"] is None

    missing_latency = replay._run_totals(
        [(None, 10, 5, 0.001), (80, 3, 2, 0.002)], 2,
    )
    assert missing_latency["latency"] == []


def test_rate_limited_is_detected_through_the_exception_chain():
    inner = RuntimeError("upstream")
    inner.status_code = 429
    try:
        try:
            raise inner
        except RuntimeError as exc:
            raise RuntimeError("wrapper") from exc
    except RuntimeError as exc:
        assert replay._is_rate_limited(exc)

    coded = RuntimeError("upstream")
    coded.code = "429"
    try:
        raise ValueError("wrapper") from coded
    except ValueError as exc:
        assert replay._is_rate_limited(exc)

    assert not replay._is_rate_limited(RuntimeError("plain"))


def test_run_live_restores_proxy_env_and_support_mock(monkeypatch):
    from backend import database, observability, proxy_config
    from backend.app.agents import support

    seen = []

    def fake_normalize():
        seen.append(os.environ.get("NO_PROXY"))
        os.environ["NO_PROXY"] = "normalized"

    def fake_run(coro):
        coro.close()
        return {"results": []}

    monkeypatch.setenv("NO_PROXY", "[::1],localhost")
    monkeypatch.setattr(proxy_config, "normalize_proxy_exclusions", fake_normalize)
    monkeypatch.setattr(support, "mock_mode", True)
    monkeypatch.setattr(database, "dispose_engines", lambda: None)
    monkeypatch.setattr(database, "init_db", lambda: None)
    monkeypatch.setattr(observability, "reset_observability", lambda: None)
    monkeypatch.setattr(replay.asyncio, "run", fake_run)
    monkeypatch.setattr(replay, "_seed_reviewed_documents", lambda: None)

    outcome = replay._run_live([sample()])

    assert outcome == {"results": []}
    assert seen == ["[::1],localhost"]
    assert os.environ["NO_PROXY"] == "[::1],localhost"
    assert support.mock_mode is True


@pytest.mark.parametrize("target", ["samples", "answers"])
def test_output_must_not_overwrite_an_input_file(tmp_path, target):
    samples = file_with(tmp_path / "samples.json", sample("问题", "答案"))
    answers = write_json(tmp_path / "answers.json", ["答案"])
    output = samples if target == "samples" else answers
    with pytest.raises(SystemExit) as error:
        replay.main([
            "--samples", str(samples),
            "--answers", str(answers),
            "--output", str(output),
        ])
    assert error.value.code == 2
    assert json.loads(samples.read_text(encoding="utf-8"))["samples"]
    assert json.loads(answers.read_text(encoding="utf-8")) == ["答案"]
