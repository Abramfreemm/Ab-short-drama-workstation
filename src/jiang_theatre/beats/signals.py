"""Conservative lexical hints, not claims about what characters actually did."""

from __future__ import annotations

import re
from typing import Literal

BeatTag = Literal[
    "conflict",
    "reveal",
    "secret",
    "breakdown",
    "tender",
    "closure",
    "decision",
    "discovery",
    "reaction",
    "action",
]

# A single ordered catalogue drives classification, priority, counts and display labels.
_RULES: tuple[tuple[BeatTag, str, str], ...] = (
    (
        "conflict",
        "冲突",
        r"争吵|吵架|争执|威胁|恐吓|砸碎|砸坏|砸|摔碎|摔坏|拍桌|打人|动手|怒吼|咆哮|掐住|撕碎|撕毁|滚出|赶出去|闭嘴|\b(?:shouts?|slams?|smashes|threatens?|shut up)\b",
    ),
    (
        "reveal",
        "揭示",
        r"原来|其实|竟然|身份(?!证)|真名|这是原件|真相是|挪用公款|\b(?:actually|turns out|real name|the truth is)\b",
    ),
    ("secret", "秘密与证据", r"秘密|证据|隐情|报告原件|转账截图|\b(?:secret|evidence|proof)\b"),
    ("breakdown", "情绪失控", r"哽咽|崩溃|对不起|别走|哭|瘫坐|\b(?:sobs?|cries|sorry)\b"),
    (
        "tender",
        "温情",
        r"别怕|我在(?=[，,\s]|$)|陪你|谢谢|喜欢|\b(?:thank you|love you|stay with you)\b",
    ),
    ("closure", "收束", r"不会放过|好自为之|等着|记住|\bjust you wait\b"),
    (
        "decision",
        "抉择",
        r"签字|(?<!让)我签(?=[，,\s]|$)|决定|答应|拒绝|我要|必须|\b(?:decided?|must|refuse[ds]?)\b",
    ),
    ("discovery", "发现", r"发现|找到|看见|听见|原来|\b(?:finds?|found|discovers?|notices?)\b"),
    (
        "reaction",
        "反应",
        r"脸色骤变|愣住|愣在|震惊|怔住|倒吸一口气|声音发颤|瞪大双眼|\b(?:gasps?|freezes|stunned)\b",
    ),
    (
        "action",
        "动作",
        r"走进|走出|走向|冲向|转身|回头|起身|站起|坐下|跪下|抬头|低头|推门|开门|关门|拿起|放下|递给|接过|掏出|取出|握住|抓住|甩开|扔下|举起|挥手|点头|摇头|奔跑|跑向|追上|离开|进入|拥抱|亲吻|跪|跌倒|倒下|砸|摔|撕碎|撕毁|换上|身穿|\b(?:walks?|enters?|places?|turns?|opens?|grabs?|hands over)\b",
    ),
)
PRIORITY = {tag: i for i, (tag, _, _) in enumerate(_RULES)}
LABELS: dict[str, str] = {tag: label for tag, label, _ in _RULES}
LABELS["neutral"] = "铺陈"
_PATTERNS = tuple((tag, re.compile(pattern, re.I)) for tag, _, pattern in _RULES)
_UNCERTAIN = re.compile(
    r"没有|不会(?!放过)|不能|不要|并非|并未|不曾|未曾|不(?!会放过|起)|没|未|无|勿|"
    r"别(?:砸|摔|签|决定|答应|拒绝|发现|找到|看见|听见|哭|哽咽|说对不起|泄露秘密|暴露身份|说出真名)|"
    r"如果|假如|假设|假使|要是|若是|倘|万一|一旦|假装|假扮|假想|想象|梦见|吗|是否|能否|会不会|"
    r"\b(?:no|not|never|if|unless|suppose|without|[a-z]+n['’]t)\b",
    re.I,
)
_END = re.compile(r"[。！？?!；;\r\n]+|\.(?=\s|$)|\Z")
_QUOTES = {"“": "”", "‘": "’", "「": "」", "『": "』", '"': '"', "'": "'"}
_MARKER = re.compile(r"^\s*([△▲◆●○□■▽▼◇★☆])(?=\s*\S)")


def mask_quotes(text: str, stack: list[str]) -> str:
    """Blank quoted content in place by coordinate. The caller controls quote scope."""
    chars = list(text)
    for i, char in enumerate(text):
        if (
            char in "'’"
            and i
            and i + 1 < len(text)
            and text[i - 1].isascii()
            and text[i - 1].isalnum()
            and text[i + 1].isalnum()
        ):
            continue  # English contraction, not a quotation delimiter.
        if stack and char == stack[-1]:
            stack.pop()
            chars[i] = " "
        elif char in _QUOTES:
            stack.append(_QUOTES[char])
            chars[i] = " "
        elif stack and char not in "\r\n":
            chars[i] = " "
    return "".join(chars)


def signal_evidence(
    text: str, *, quotes: list[str] | None = None
) -> tuple[tuple[BeatTag, int, int, int], ...]:
    """Per tag: total hits and first word span (or an explicit action marker as fallback)."""
    counts: dict[BeatTag, int] = {}
    first: dict[BeatTag, tuple[int, int]] = {}
    masked = mask_quotes(text, quotes if quotes is not None else [])
    offset = 0
    for line in masked.splitlines(keepends=True):
        start = 0
        marker = _MARKER.match(line)
        for boundary in _END.finditer(line):
            body = line[start : boundary.start()]
            base = offset + start
            start = boundary.end()
            if (
                not body.strip(" \t（）()【】[]")
                or "?" in boundary[0]
                or "？" in boundary[0]
                or _UNCERTAIN.search(body)
            ):
                continue
            for tag, pattern in _PATTERNS:
                for match in pattern.finditer(body):
                    counts[tag] = counts.get(tag, 0) + 1
                    first.setdefault(tag, (base + match.start(), base + match.end()))
            if marker:
                counts["action"] = counts.get("action", 0) + 1
                first.setdefault("action", (offset + marker.start(1), offset + marker.end(1)))
                marker = None
        offset += len(line)
    return tuple((tag, counts[tag], *first[tag]) for tag in PRIORITY if tag in counts)


def beat_signals(text: str) -> tuple[tuple[str, int], ...]:
    return tuple((tag, count) for tag, count, _, _ in signal_evidence(text))
