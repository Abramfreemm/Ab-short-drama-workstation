"""One visibility filter for camera evidence and historical asset candidates."""

from __future__ import annotations

import re

from jiang_theatre.beats.signals import mask_quotes
from jiang_theatre.models import SourceLine

_REMOTE = re.compile(
    r"电话(?:里|中|(?:那|另一)[头端边]|对面|声|音)|听筒|扬声器|广播(?:里|中|声|音)|"
    r"(?:^|[\s，,、；;])门外(?=$|[\s，,、；;]|传来)|画外|幕后|场外|不入镜|远端|对讲机|旁白|内心|心声|"
    r"(?<![A-Za-z])(?:off[- ]?(?:screen|camera)|(?:v\.?o|o\.?s)\.?|voice[- ]?over|"
    r"on (?:the )?phone|over (?:the )?(?:phone|radio))(?![A-Za-z])",
    re.I,
)
_REMOTE_LABEL = re.compile(r"电话|广播|narrator|radio|phone|speakerphone|broadcast", re.I)
_END = re.compile(r"[。！？?!；;\r\n]+|\.(?=\s|$)|\Z")
# Filter whole sentences before assigning spans to individual timing slots. A
# negation or closing question mark may appear several slots away from the noun.
_DOUBT = re.compile(
    r"没|未|(?<!一言)不(?!会放过|起|锈钢)|并非|否认|勿|别(?!走|怕|人)|无(?!言|声|际)|"
    r"如果|假如|假设|假使|假若|假定|要是|若是|(?:^|[（(，,])若|倘|万一|一旦|的话|假装|假扮|是否|能否|吗|"
    r"想象|想像|臆想|幻想|设想|假想|梦见|梦到|梦里|脑海|幻觉|仿佛|好像|似乎|也许|可能|"
    r"\b(?:no|not|never|unless|if|suppose|without|[a-z]+n['’]t|imagines?|dreams?|might|would)\b",
    re.I,
)
_INTENT = re.compile(
    r"拒绝|拒不|想|打算|准备|计划|试图|企图|试着|正要|差点|险些|回忆|忆起|提到|提及|谈起|谈论|说起|转述|别走[进出向]|"
    r"\b(?:refuse[sd]? to|plans? to|tries to|almost|remembers?|mentions?)\b",
    re.I,
)


def is_remote(row: SourceLine) -> bool:
    """Only the dialogue channel and labels, never the words being spoken."""
    return row.kind == "dialogue" and (
        row.voice == "vo"
        or "门外" in (row.speaker or "")
        or any(
            _REMOTE.search(label) or _REMOTE_LABEL.fullmatch(label)
            for label in (row.emotion, row.speaker)
            if label
        )
    )


def complete_prop(text: str, end: int) -> bool:
    """A phone case, number or ringtone alone is not a visible phone."""
    return not text.startswith(("壳", "套", "号码", "铃声"), end)


def asserted(text: str, quotes: list[str], *, direction: bool) -> str:
    """Blank uncertain statements while preserving exact offsets and quote state."""
    masked = mask_quotes(text, quotes)
    parts: list[str] = []
    start = 0
    for stop in _END.finditer(masked):
        body = masked[start : stop.start()]
        if (
            "?" in stop[0]
            or "？" in stop[0]
            or _DOUBT.search(body)
            or (direction and _INTENT.search(body))
        ):
            body = " " * len(body)
        parts.extend((body, stop[0]))
        start = stop.end()
    return "".join(parts)
