from arkitect.types.llm.model import ToolDetail

from backend.evaluations.checks import ACCOUNT_ID, check_tool


def test_wrong_linked_order_or_status_cannot_pass_on_correct_reply():
    case = {"tool": "order_check", "order_id": "O1", "status": "已发货"}
    trace = ToolDetail(name="order_check", input={"account_id": ACCOUNT_ID, "order_id": "O1"},
                       output=[{"order_id": "O1", "status": "已发货"}])
    assert check_tool(case, [trace], "O1 已发货")
    trace.input["order_id"] = "O2"
    assert not check_tool(case, [trace], "O1 已发货")
    trace.input["order_id"] = "O1"
    trace.output[0]["status"] = "未发货"
    assert not check_tool(case, [trace], "O1 已发货")


def test_tracking_must_match_input_output_and_answer():
    case = {"tool": "pack_track", "order_id": "O1", "tracking_number": "T1", "tracking_status": "运输中"}
    trace = ToolDetail(name="pack_track",
                       input={"account_id": ACCOUNT_ID, "order": {"order_id": "O1", "tracking_number": "T1"}},
                       output={"tracking_number": "T1", "current_status": "运输中"})
    assert check_tool(case, [trace], "运输中")
    assert not check_tool(case, [trace], "已签收")
    assert not check_tool(case, [trace, trace], "运输中")
    trace.input["order"]["tracking_number"] = "T2"
    assert not check_tool(case, [trace], "运输中")
    trace.input["order"]["tracking_number"] = "T1"
    trace.output["tracking_number"] = "T2"
    assert not check_tool(case, [trace], "运输中")
