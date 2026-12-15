"""Structured synthetic scenarios combined at runtime by the offline baseline.

The fixtures include a fictional 10-model catalog
with four attributes each, a small synthetic return policy, synthetic orders
and shipping events, and scripted conversation turns. `build_cases` expands
the tables into 200+ distinct cases, so the expectations stay reviewable and
no production data is copied or mutated.
"""

MODELS = (
    {"model": "X1", "width": "65 至 90 毫米", "load": "1.5 公斤",
     "warranty": "12 个月", "compat": "4.7 至 6.7 英寸手机"},
    {"model": "X2", "width": "70 至 95 毫米", "load": "1.8 公斤",
     "warranty": "18 个月", "compat": "5.0 至 6.8 英寸手机"},
    {"model": "X3", "width": "60 至 85 毫米", "load": "1.2 公斤",
     "warranty": "12 个月", "compat": "4.5 至 6.5 英寸手机"},
    {"model": "X5", "width": "75 至 100 毫米", "load": "2.0 公斤",
     "warranty": "24 个月", "compat": "5.5 至 7.0 英寸手机"},
    {"model": "M2", "width": "55 至 80 毫米", "load": "1.0 公斤",
     "warranty": "12 个月", "compat": "4.3 至 6.1 英寸手机"},
    {"model": "M7", "width": "80 至 105 毫米", "load": "2.5 公斤",
     "warranty": "24 个月", "compat": "5.8 至 7.2 英寸手机"},
    {"model": "S1", "width": "62 至 88 毫米", "load": "1.4 公斤",
     "warranty": "6 个月", "compat": "4.6 至 6.6 英寸手机"},
    {"model": "S3", "width": "68 至 92 毫米", "load": "1.6 公斤",
     "warranty": "18 个月", "compat": "4.8 至 6.9 英寸手机"},
    {"model": "C5", "width": "72 至 98 毫米", "load": "1.9 公斤",
     "warranty": "12 个月", "compat": "5.1 至 6.9 英寸手机"},
    {"model": "C7", "width": "78 至 102 毫米", "load": "2.2 公斤",
     "warranty": "36 个月", "compat": "5.6 至 7.4 英寸手机"},
)

# Each attribute owns one document per model plus three paraphrased queries.
ATTRIBUTES = (
    {
        "key": "width",
        "label": "适配宽度",
        "answer": "适配宽度 {width}，金属夹臂可夹持对应机型。",
        "queries": (
            "{m} 车载支架的适配宽度是多少",
            "{m} 车载支架适配多宽手机",
            "{m} 车载支架的宽度范围多大",
        ),
    },
    {
        "key": "load",
        "label": "承重上限",
        "answer": "承重上限 {load}，支架托盘可承放平板。",
        "queries": (
            "{m} 车载支架承重多少公斤",
            "{m} 车载支架最大承重是多少",
            "{m} 车载支架承重上限多少",
        ),
    },
    {
        "key": "warranty",
        "label": "保修期限",
        "answer": "保修 {warranty}，质保期内免费维修。",
        "queries": (
            "{m} 车载支架保修多久",
            "{m} 车载支架的质保期限",
            "{m} 车载支架保修期多久",
        ),
    },
    {
        "key": "compat",
        "label": "兼容机型",
        "answer": "兼容 {compat}，并支持 MagSafe 磁吸机型。",
        "queries": (
            "{m} 车载支架兼容哪些手机",
            "{m} 车载支架适用哪些机型",
            "{m} 车载支架兼容什么手机",
        ),
    },
)

POLICIES = (
    {
        "question": "退货申请期限是多久",
        "answer": "签收后 7 天内可申请退货。",
        "queries": ("退货申请期限是多少天", "签收后几天内可以退货"),
    },
    {
        "question": "退货运费谁承担",
        "answer": "质量问题由商家承担运费，非质量问题由顾客承担。",
        "queries": ("退货的运费谁出", "质量问题的退货运费谁承担"),
    },
    {
        "question": "退货需要哪些条件",
        "answer": "商品需保持完好，配件和包装齐全。",
        "queries": ("退货需要满足什么条件", "退货商品要满足哪些要求"),
    },
)

# Queries that must produce no FAQ hits at all in the synthetic scope.
NO_ANSWER_QUERIES = (
    "X9 车载支架适配宽度",
    "X9 车载支架保修多久",
    "Z8 车载支架承重上限",
    "附近的电影院",
    "%",
    "可以帮我写首诗吗",
    "退款凭证编号怎么查",
    "请问你们支持开发票吗",
    "我的订单什么时候发货",
    "退货地址在哪里查看",
    "怎么联系人工客服",
    "这件商品支持七天无理由吗",
    "车载香薰怎么补货",
    "订单可以开发票吗",
)

FOLLOW_UPS = (
    ("width", "那这个适配宽度呢？"),
    ("warranty", "那保修多久？"),
)

# Synthetic orders live only in the isolated evaluation database.
ORDERS = (
    {"order_id": "EV-20260101", "status": "已发货", "product": "X1 车载支架",
     "tracking": "SF100000000001",
     "events": (("已揽收", "杭州转运中心"), ("运输中", "北京转运中心"))},
    {"order_id": "EV-20260102", "status": "已发货", "product": "X2 车载支架",
     "tracking": "SF100000000002",
     "events": (("已揽收", "上海转运中心"), ("派送中", "北京朝阳网点"))},
    {"order_id": "EV-20260103", "status": "已发货", "product": "X3 车载支架",
     "tracking": "SF100000000003",
     "events": (("运输中", "广州转运中心"), ("已签收", "广州天河网点"))},
    {"order_id": "EV-20260104", "status": "已发货", "product": "X5 车载支架",
     "tracking": "SF100000000004",
     "events": (("已揽收", "成都转运中心"), ("运输中", "西安转运中心"))},
    {"order_id": "EV-20260105", "status": "已发货", "product": "M2 车载支架",
     "tracking": "SF100000000005",
     "events": (("已揽收", "上海转运中心"), ("已揽收", "苏州转运中心"))},
    {"order_id": "EV-20260106", "status": "已发货", "product": "M7 车载支架",
     "tracking": "SF100000000006",
     "events": (("运输中", "深圳转运中心"), ("派送中", "上海浦东网点"))},
    {"order_id": "EV-20260107", "status": "未发货", "product": "S1 车载支架",
     "tracking": None, "events": ()},
    {"order_id": "EV-20260108", "status": "未发货", "product": "S3 车载支架",
     "tracking": None, "events": ()},
)

ORDER_QUERIES = (
    ("查看我的订单", "EV-20260101"),
    ("我买过什么", "EV-20260102"),
    ("订单状态是什么", "EV-20260103"),
    ("帮我查一下订单", "EV-20260104"),
    ("这笔订单现在什么状态", "EV-20260105"),
    ("我的订单到哪一步了", "EV-20260106"),
    ("查下订单进度", "EV-20260107"),
    ("订单发货了吗", "EV-20260108"),
)

TRACKING_QUERIES = (
    ("我的快递送到哪了", "EV-20260101"),
    ("查一下物流进度", "EV-20260102"),
    ("包裹到哪了", "EV-20260103"),
    ("帮我看看配送进度", "EV-20260104"),
    ("快递现在在哪个城市", "EV-20260105"),
    ("查快递轨迹", "EV-20260106"),
)

HANDOFF_QUERIES = (
    "我要退款",
    "请直接给我退货",
    "帮我申请退款，订单 EV-20260101",
    "我不想走流程，直接退款",
    "我要投诉并要求赔偿",
    "转人工客服",
)

RETURN_POLICY_QUERIES = (
    "退货运费你们出吗",
    "退款要多久到账",
    "退货流程是什么",
    "退款需要哪些材料",
    "退货政策是怎样的",
    "售后换货需要什么条件",
    "退货怎么申请",
    "退款规则是什么",
    "换货流程是什么",
    "售后需要哪些凭证",
)


def _question(model, attribute):
    return f"{model['model']} 车载支架{attribute['label']}"


def build_cases():
    """Expand the tables into documents and verifiable cases.

    Group names double as report keys, so each expectation type stays
    traceable to the synthetic table it came from.
    """
    documents, knowledge = [], []
    questions = {
        (model["model"], attribute["key"]): _question(model, attribute)
        for model in MODELS
        for attribute in ATTRIBUTES
    }
    answers = {
        (model["model"], attribute["key"]): attribute["answer"].format(**model)
        for model in MODELS
        for attribute in ATTRIBUTES
    }

    for model in MODELS:
        for attribute in ATTRIBUTES:
            question = questions[(model["model"], attribute["key"])]
            documents.append({"question": question, "answer": answers[(model["model"], attribute["key"])]})
            knowledge.append({
                "group": "单轮商品属性", "case": f"{model['model']}/{attribute['label']}/原问题",
                "turns": [question], "target": question, "forbidden": [],
            })
            for index, template in enumerate(attribute["queries"], 1):
                knowledge.append({
                    "group": "单轮商品属性",
                    "case": f"{model['model']}/{attribute['label']}/改写{index}",
                    "turns": [template.format(m=model["model"])],
                    "target": question, "forbidden": [],
                })

    # Same-category sibling models share attribute wording: top-1 must still
    # resolve to the model the customer names.
    for index, model in enumerate(MODELS):
        attribute = ATTRIBUTES[index % len(ATTRIBUTES)]
        sibling = MODELS[(index + 1) % len(MODELS)]
        knowledge.append({
            "group": "同类型号区分",
            "case": f"{model['model']}/{attribute['label']}/同类型号",
            "turns": [f"我买的是 {model['model']} 车载支架，{attribute['label']}是多少"],
            "target": questions[(model["model"], attribute["key"])],
            "forbidden": [questions[(sibling["model"], attribute["key"])]],
        })

    # Explicit switch: the second turn names another model, so only the new
    # model's evidence is acceptable.
    for index, model in enumerate(MODELS):
        target = MODELS[(index + 1) % len(MODELS)]
        knowledge.append({
            "group": "显式型号切换",
            "case": f"{model['model']}->{target['model']}/适配宽度",
            "turns": [
                questions[(model["model"], "width")],
                answers[(model["model"], "width")],
                f"换成 {target['model']} 呢？适配宽度",
            ],
            "target": questions[(target["model"], "width")],
            "forbidden": [questions[(model["model"], "width")]],
        })

    # Anaphoric follow-ups rely on conversation history: the followed-up
    # attribute must stay attached to the previously named model.
    for index, model in enumerate(MODELS):
        sibling = MODELS[(index + 1) % len(MODELS)]
        for attribute_key, follow_up in FOLLOW_UPS:
            knowledge.append({
                "group": "连续追问",
                "case": f"{model['model']}/{attribute_key}/追问",
                "turns": [
                    questions[(model["model"], "width")],
                    answers[(model["model"], "width")],
                    follow_up,
                ],
                "target": questions[(model["model"], attribute_key)],
                "forbidden": [questions[(sibling["model"], attribute_key)]],
            })

    for query in NO_ANSWER_QUERIES:
        knowledge.append({
            "group": "无答案拒答", "case": query,
            "turns": [query], "target": None, "forbidden": [],
        })

    for policy in POLICIES:
        documents.append({"question": policy["question"], "answer": policy["answer"]})
        for index, query in enumerate(policy["queries"], 1):
            knowledge.append({
                "group": "退货政策知识", "case": f"{policy['question']}/改写{index}",
                "turns": [query], "target": policy["question"], "forbidden": [],
            })

    tool_cases = []
    for query, order_id in ORDER_QUERIES:
        order = next(item for item in ORDERS if item["order_id"] == order_id)
        tool_cases.append({
            "group": "订单查询", "case": order_id, "query": query, "tool": "order_check",
            "order_id": order_id, "status": order["status"], "tracking_number": None,
        })
    for query, order_id in TRACKING_QUERIES:
        order = next(item for item in ORDERS if item["order_id"] == order_id)
        tool_cases.append({
            "group": "物流查询", "case": order_id, "query": query, "tool": "pack_track",
            "order_id": order_id, "status": order["status"],
            "tracking_number": order["tracking"], "tracking_status": order["events"][-1][0],
        })

    return {
        "documents": documents,
        "knowledge": knowledge,
        "orders": [dict(order) for order in ORDERS],
        "tool_cases": tool_cases,
        "handoff": [{"group": "转人工", "case": query, "query": query, "phrase": "转人工"}
                    for query in HANDOFF_QUERIES],
        "policy": [{"group": "退货政策客服", "case": query, "query": query,
                    "phrase": "运费" if "运费" in query else "到账时间" if "到账" in query else "售后入口"}
                   for query in RETURN_POLICY_QUERIES],
    }
