"""Decode timed subtitles into screenplay turns, retaining source lines and cue times."""

import re
from collections.abc import Iterator
from html import unescape

from jiang_theatre.provenance import Origin, Row
from jiang_theatre.text import InputSecurityError

# Hours are bounded before integer conversion. ASS uses centiseconds, not milliseconds.
_CLOCKS = {
    "srt": re.compile(r"([0-9]{1,6}):([0-5][0-9]):([0-5][0-9])[,.]([0-9]{3})"),
    "vtt": re.compile(r"(?:([0-9]{2,6}):)?([0-5][0-9]):([0-5][0-9])\.([0-9]{3})"),
    "ass": re.compile(r"([0-9]{1,6}):([0-5][0-9]):([0-5][0-9])\.([0-9]{2})"),
}
_HAN = re.compile(r"[\u3400-\u9fff]")
_LABEL = re.compile(r"([\u3400-\u9fff·]{1,20}|[A-Za-z][A-Za-z .'’\-]{0,35})\s*[:：](?!//)(.+)")
_MARKUP = re.compile(
    r"</?(?:b|i|s|u|font|span|ruby|rt|lang|c|v|br)(?=[.\s/>])[^<>]*>"
    r"|<(?:[0-9]+:)?[0-9]{2}:[0-9]{2}\.[0-9]{3}>|\{\\[^{}]*\}|<!--|-->",
    re.I,
)
_VOICE = re.compile(r"<v(?:\.[^\s<>]+)?\s+([^<>]+)>", re.I)
_ASS_BLOCK = re.compile(r"\{([^{}]*)\}")
_DEFAULT_FIELDS = [
    "layer",
    "start",
    "end",
    "style",
    "name",
    "marginl",
    "marginr",
    "marginv",
    "effect",
    "text",
]


def _millis(clock: str, fmt: str) -> int:
    match = _CLOCKS[fmt].fullmatch(clock.strip())
    if not match:
        raise InputSecurityError("字幕时间格式错误")
    hours, minutes, seconds, fraction = match.groups()
    whole_seconds = (int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)
    return whole_seconds * 1000 + int(fraction.ljust(3, "0"))


def _times(start: str, end: str, fmt: str) -> tuple[int, int]:
    left, right = _millis(start, fmt), _millis(end, fmt)
    if right <= left:
        raise InputSecurityError("字幕结束时间必须晚于开始时间")
    return left, right


def _render(name: str, parts: list[str]) -> str:
    body = " ".join(parts)
    if not name:
        return body
    return name + ("：" if _HAN.search(name) else ": ") + body


def _turns(
    pieces: Iterator[tuple[int, str, str]], cue: int, times: tuple[int, int]
) -> Iterator[Row]:
    """Join visual wraps, but never join two distinct turns or invent a speaker."""
    parts: list[str] = []
    speaker = previous_voice = ""
    first = last = 0
    for number, voice, raw in pieces:
        text = " ".join(raw.split())
        if not text:
            continue
        dashed = text[0] in "-—–·"
        candidate = text[1:].lstrip() if dashed else text
        label = _LABEL.fullmatch(candidate)
        name = voice
        if label and (not voice or label[1].strip().casefold() == voice.casefold()):
            name, text = voice or label[1].strip(), label[2].strip()
        elif voice and dashed and candidate:
            text = candidate
        if parts and (dashed or label or voice != previous_voice):
            yield (
                _render(speaker, parts),
                Origin(start=first, end=last, cue=cue, start_ms=times[0], end_ms=times[1]),
            )
            parts = []
        if not parts:
            speaker, first = name, number
        parts.append(text)
        previous_voice, last = voice, number
    if parts:
        yield (
            _render(speaker, parts),
            Origin(start=first, end=last, cue=cue, start_ms=times[0], end_ms=times[1]),
        )


def _decode(text: str) -> str:
    try:
        return unescape(text)
    except ValueError:
        raise InputSecurityError("字幕字符引用无效") from None


def _web_pieces(lines: list[str], first: int, stop: int) -> Iterator[tuple[int, str, str]]:
    voice = ""
    comment = False
    for index in range(first, stop):
        line = lines[index]
        pos = 0
        chunks = []
        for tag in _MARKUP.finditer(line):
            if not comment:
                chunks.append(line[pos : tag.start()])
            pos = tag.end()
            markup = tag[0].lower()
            if comment:
                comment = markup != "-->"
            elif markup == "<!--":
                comment = True
            elif markup == "-->":
                raise InputSecurityError("字幕时间行缺少分隔")
            elif markup.startswith(("<v", "</v", "<br")):
                yield index + 1, voice, _decode("".join(chunks))
                chunks = []
                if not markup.startswith("<br"):
                    match = _VOICE.fullmatch(tag[0])
                    voice = " ".join(_decode(match[1]).split()) if match else ""
        if not comment:
            chunks.append(line[pos:])
        yield index + 1, voice, _decode("".join(chunks))


def _timed_rows(lines: list[str], fmt: str) -> Iterator[Row]:
    vtt = fmt == "vtt"
    index = cue = 0
    if vtt:
        if not re.fullmatch(r"WEBVTT(?:[ \t].*)?", lines[0]):
            raise InputSecurityError("缺少 WebVTT 文件头")
        index = 1
        while index < len(lines) and lines[index] and "-->" not in lines[index]:
            index += 1
    while index < len(lines):
        if not lines[index]:
            index += 1
            continue
        first = index
        while index < len(lines) and lines[index]:
            index += 1
        head = lines[first]
        if vtt and (head in {"STYLE", "REGION"} or head.split(maxsplit=1)[0] == "NOTE"):
            continue
        if "-->" not in head:
            if not vtt and not re.fullmatch(r"[0-9]+", head):
                raise InputSecurityError("字幕序号无效")
            first += 1
        if first >= index or lines[first].count("-->") != 1:
            raise InputSecurityError("缺少有效字幕时间行")
        start, end = lines[first].split("-->")
        # Cue settings and SRT positioning coordinates follow the end clock.
        times = _times(start, re.split(r"[ \t]", end.lstrip(), maxsplit=1)[0], fmt)
        cue += 1
        yield from _turns(_web_pieces(lines, first + 1, index), cue, times)


def _ass_pieces(number: int, name: str, text: str) -> Iterator[tuple[int, str, str]]:
    chunks = []
    drawing = False
    pos = 0
    for block in _ASS_BLOCK.finditer(text):
        if not drawing:
            chunks.append(text[pos : block.start()])
        for mode in re.finditer(r"\\p([0-9]+)", block[1]):
            drawing = bool(mode[1].strip("0"))
        pos = block.end()
    if not drawing:
        chunks.append(text[pos:])
    for piece in re.split(r"\\[nN]", "".join(chunks).replace(r"\h", " ")):
        yield number, name, piece


def _ass_rows(lines: list[str]) -> Iterator[Row]:
    events = False
    fields = _DEFAULT_FIELDS
    cue = 0
    for number, line in enumerate(lines, 1):
        if line.startswith("[") and line.endswith("]"):
            events = line.lower() == "[events]"
            fields = _DEFAULT_FIELDS
            continue
        if not events:
            continue
        key, _, data = line.partition(":")
        kind = key.strip().lower()
        if kind == "format":
            fields = [field.strip().lower() for field in data.split(",")]
            columns = set(fields)
            if (
                "" in columns
                or not {"start", "end", "text"} <= columns
                or len(fields) != len(columns)
            ):
                raise InputSecurityError("字幕事件列定义无效")
        elif kind == "dialogue":
            # Text alone can contain commas. Split all other fields from their respective ends.
            idx = fields.index("text")
            values = data.split(",", idx)
            values[-1:] = values[-1].rsplit(",", len(fields) - idx - 1)
            if len(values) != len(fields):
                raise InputSecurityError("字幕事件字段缺失")
            row = dict(zip(fields, values, strict=True))
            times = _times(row["start"], row["end"], "ass")
            name = " ".join(row.get("name", row.get("actor", "")).split())
            cue += 1
            yield from _turns(_ass_pieces(number, name, row["text"]), cue, times)


def subtitle_rows(text: str, fmt: str) -> Iterator[Row]:
    """Yield single-line turns in source order; cue numbers are independent of file IDs."""
    lines = [line.strip() for line in text.removeprefix("\ufeff").split("\n")]
    if fmt in {"srt", "vtt"}:
        rows = _timed_rows(lines, fmt)
    elif fmt in {"ass", "ssa"}:
        rows = _ass_rows(lines)
    else:
        raise InputSecurityError("不支持的字幕格式")
    found = False
    for row in rows:
        found = True
        yield row
    if not found:
        raise InputSecurityError("未找到有效字幕正文")
