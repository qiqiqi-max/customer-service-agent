"""Local FAQ ranking using lexical BM25 and sparse domain concepts."""

import math
import re
import unicodedata
from collections import Counter

# Group terms by meaning. The first term is the canonical dimension.
CONCEPTS = (
    ("物流", "包裹", "快递", "运输", "运单", "配送", "物流轨迹"),
    ("进度", "轨迹", "到哪", "到哪里", "位置"),
    ("收货地址", "收件地点", "收件地址", "送货地址", "收货地点"),
    ("修改", "更改", "换个", "更换", "编辑"),
    ("发货", "发出", "出库"),
    ("退款", "退钱", "退回款项"),
    ("到账", "收到钱", "入账"),
    ("多久", "多长时间", "几天", "几日", "多长", "期限"),
    ("保修", "质保", "保质期内维修"),
    ("退货", "寄回", "退回商品"),
    ("运费", "邮费", "快递费", "配送费"),
    ("承担", "谁出", "谁付", "谁承担"),
    ("到货", "补货", "有货", "上架"),
    ("提醒", "通知", "告知"),
    ("发票", "开票", "票据"),
    ("抬头", "开票名称"),
    ("下载", "导出"),
    ("查询", "查看", "查一下"),
    ("取消", "撤销", "撤回"),
)
STOP = {"请问", "可以", "怎么", "如何", "一下", "什么", "多少", "是否", "我的", "你们", "时候"}
GENERIC = {"多久", "查询", "修改", "承担", "提醒", "进度"}
MODEL = re.compile(r"(?<![a-z0-9])[a-z]+[-_]?\d+[a-z0-9-]*")

# Group product-attribute terms by meaning. The first term is the canonical attribute.
# Rankers share this so a chunk about a different attribute of the same product
# (e.g. fitting width) cannot win over the attribute actually asked about.
ATTRIBUTES = (
    ("尺寸", "长宽高", "宽度", "高度", "长度", "厚度", "多宽", "多高", "多长", "多大",
     "厘米", "毫米", "大小", "width", "height", "length", "dimension", "size"),
    ("承重", "负重", "载重", "承载", "weight", "load"),
    ("容量", "装多少", "放多少", "装得下", "放得下", "容积", "capacity"),
    ("质保", "保修", "保修期", "质保期", "保质期", "warranty", "guarantee"),
    ("适配", "兼容", "适用", "适用于", "机型", "型号", "手机型号", "适配机型",
     "车型", "支持哪些", "适合", "支持 iphone", "compatible", "compatibility", "fits", "supported models"),
    ("价格", "价钱", "售价", "多少钱", "优惠", "折扣", "预算", "price", "cost", "discount"),
)
# "适配宽度" / "适用尺寸" describe one dimension, not the compatible models.
_SIZE_PHRASE = re.compile(
    r"(?:适配|适用|兼容)(?:宽度|尺寸|长度|高度|厚度|直径|多宽|多大|多长|多高)"
)


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold().strip()


def attributes(text):
    value = _SIZE_PHRASE.sub("尺寸", normalize(text).replace("多长时间", "多久"))
    value = re.sub(r"(?<![a-z])(?:cm|mm)\b", "尺寸", value)
    return {group[0] for group in ATTRIBUTES if any(term in value for term in group)}


def concepts(text):
    return {group[0] for group in CONCEPTS if any(word in text for word in group)}


def tokens(text):
    for word in re.findall(r"[a-z0-9_-]+|[\u4e00-\u9fff]+", text):
        if word.isascii():
            yield word
        else:
            for i in range(len(word) - 1):
                if word[i:i + 2] not in STOP:
                    yield word[i:i + 2]


def candidate_terms(query):
    value = normalize(query[:256])
    meaning = concepts(value)
    expanded = [word for group in CONCEPTS if group[0] in meaning - GENERIC for word in group]
    return list(dict.fromkeys([*expanded, *tokens(value)]))[:40]


def rank(query, documents, limit):
    """Fuse independent rankings, then prioritize exact questions and specific evidence."""
    query = normalize(query)
    lexical = set(tokens(query[:256]))
    meaning = concepts(query)
    models = set(MODEL.findall(query))
    requested = attributes(query)
    candidates = []
    df = Counter()
    for doc in documents:
        question = normalize(doc["question"])
        answer = normalize(doc["answer"])
        if models and not models.issubset(MODEL.findall(question + " " + answer)):
            continue
        question_terms = Counter(tokens(question))
        relevant = requested & (attributes(question) or attributes(answer[:512]))
        shared = meaning & concepts(question)
        match = query in question or query in answer
        # A broad topic alone (e.g. refund) cannot answer a specific follow-up.
        related = (shared - GENERIC) and (len(shared) >= 2 or len(lexical) <= 2)
        if not match and len(lexical & question_terms.keys()) < 2 and not related and not (models and relevant):
            continue
        terms = question_terms + Counter(tokens(answer[:512]))
        df.update(terms.keys())
        cosine = len(shared) / math.sqrt(max(1, len(meaning) * len(concepts(question))))
        candidates.append((doc, terms, cosine, question == query, match, len(relevant)))
    if not candidates:
        return []
    count = len(candidates)
    avg = sum(terms.total() for _, terms, *_ in candidates) / count or 1
    bm25, semantic = {}, {}
    for doc, terms, similarity, *_ in candidates:
        norm = 1.2 * (0.25 + 0.75 * terms.total() / avg)
        bm25[doc["id"]] = sum(
            math.log(1 + (count - df[t] + 0.5) / (df[t] + 0.5)) * terms[t] * 2.2 / (terms[t] + norm)
            for t in sorted(lexical & terms.keys())
        )
        semantic[doc["id"]] = similarity
    fused = Counter()
    for scores in (bm25, semantic):
        for index, key in enumerate(sorted(scores, key=scores.get, reverse=True), 1):
            if scores[key] > 0:
                fused[key] += 1 / (60 + index)

    def score(row):
        doc, _, similarity, exact, match, relevance = row
        return (exact, match, relevance, fused[doc["id"]] + similarity / 100, doc["score"], doc["id"])

    return [dict(row[0]) for row in sorted(candidates, key=score, reverse=True)[:limit]]
