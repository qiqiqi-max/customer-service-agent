"""Remove common customer identifiers from reusable FAQ text."""

import re
import unicodedata


_PERSONAL_DATA = re.compile(
    r"(?<![0-9A-Za-z_.+-])[A-Za-z0-9_.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"
    r"|(?<!\d)\d{17}[\dXx](?!\d)"
    r"|(?<!\d)(?:\+?86[\s-]?)?1[3-9](?:[\s.-]?\d){9}(?!\d)"
    r"|(?<=(?:收货地址|联系地址))\s*[:：]\s*[^，。；;\r\n]+"
    r"|(?:订单号|物流单号|运单号|账号)(?:\s*[:：]\s*|\s+)[A-Za-z0-9_-]+",
)


def redact_faq_text(text: str) -> str:
    original = text.strip()
    redacted, matches = _PERSONAL_DATA.subn("[已脱敏]", unicodedata.normalize("NFKC", original))
    return redacted if matches else original
