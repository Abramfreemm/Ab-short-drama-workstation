"""Fountain physical lines and Final Draft body paragraphs to traceable script rows."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from io import StringIO
from itertools import chain, pairwise
from typing import TYPE_CHECKING

from defusedxml import ElementTree as safe_xml
from defusedxml.common import DefusedXmlException

from jiang_theatre.provenance import Origin, Row
from jiang_theatre.text import InputSecurityError

if TYPE_CHECKING:
    # Annotation only. All XML decoding goes through defusedxml with DTD disabled.
    from xml.etree.ElementTree import Element  # nosec B405

_SCENE = re.compile(
    r"^(?:(?:INT\.?/EXT|INT|EXT)\.?\s|[内外]景|[内外][\s:：·-]|场景|场\s*\d|"
    r"第\s*[0-9一二三四五六七八九十百零]+\s*[场幕]|\d{1,3}\s*[-—–.．]\s*\d{1,3})",
    re.I,
)
_EPISODE = re.compile(
    r"^(?:第\s*[0-9一二三四五六七八九十百零两]+\s*[集话回期]|EP(?:ISODE)?[ ._#-]*\d)", re.I
)
_NOTE = re.compile(r"[（(]([^()（）]+)[）)]")
_CUE = re.compile(r"(?:[A-Z][A-Z0-9 .'’\-]{0,35}|[\u3400-\u9fff·]{1,8})")
_VOICE = re.compile(r"(?<![A-Za-z])(?:V\.?O\.?|O\.?S\.?)$", re.I)
_TITLE = re.compile(
    r"^(?:title|credit|authors?|source|draft date|contact|copyright|notes)\s*:", re.I
)
_COMMENT = re.compile(r"(?<!\\)(?:/\*|\[\[)")
_EXTRA_SCENE = re.compile(r"^(?:I/E|EST|EXT\.?/INT)\.?\s", re.I)


def single_line(value: str) -> str:
    return " ".join(value.split())


def scene_heading(value: str) -> str:
    return value if _SCENE.match(value) else f"场景：{value}"


def dialogue(speaker: str, speech: str, notes: Iterable[str] = ()) -> str:
    """Combine cue extensions and directions into the parser's one note slot."""
    speaker = speaker.rstrip(":：").strip()
    name = re.split(r"[（(]", speaker, maxsplit=1)[0].strip()
    if not name or not speech or re.search(r"[:：)）]", name):
        raise InputSecurityError("台词缺少有效的说话人或正文")
    if _NOTE.sub("", speaker).strip() != name:
        raise InputSecurityError("角色括注格式无法识别")
    directions = [note.strip() for note in _NOTE.findall(speaker)]
    if (voice := _VOICE.search(name)) and voice.start():
        directions.insert(0, voice[0])
        name = name[: voice.start()].strip()
    directions.extend(note.strip(" （）()") for note in notes if note)
    if re.search(r"[\u3400-\u9fff]", name):
        return name + (f"（{'，'.join(directions)}）" if directions else "") + "：" + speech
    return name + (f" ({', '.join(directions)})" if directions else "") + ": " + speech


# A source unit is (physical line / paragraph number, kind, text). Blank units
# delimit Fountain turns but never extend their origin ranges.
def _rows(units: Iterable[tuple[int, str, str]]) -> Iterator[Row]:
    speaker = ""
    start = end = 0
    notes: list[str] = []
    words: list[str] = []
    emitted = False
    for number, kind, value in chain(units, [(0, "break", "")]):
        if kind in {"dialogue", "parenthetical"}:
            if not speaker:
                raise InputSecurityError("对白或括注缺少对应的角色行")
            if kind == "parenthetical" and not words:
                notes.append(value)
            else:
                words.append(value)
            end = number
            continue
        if speaker:
            yield dialogue(speaker, " ".join(words), notes), Origin(start=start, end=end)
            emitted = True
            speaker = ""
            notes.clear()
            words.clear()
        if kind == "character":
            speaker, start = value, number
        elif value:
            yield value, Origin(start=number, end=number)
            emitted = True
    if not emitted:
        raise InputSecurityError("未找到可读取的剧本正文")


def _fountain_lines(text: str) -> Iterator[tuple[int, str]]:
    # Discard notes/boneyards, not the physical positions of surviving lines.
    closing = ""
    title_page = False
    for number, raw in enumerate(StringIO(text), 1):
        parts: list[str] = []
        pos = 0
        while True:
            if closing:
                end = raw.find(closing, pos)
                if end < 0:
                    break
                pos, closing = end + 2, ""
            match = _COMMENT.search(raw, pos)
            if not match:
                parts.append(raw[pos:])
                break
            parts.append(raw[pos : match.start()])
            pos = match.end()
            closing = "*/" if match[0] == "/*" else "]]"
        line = single_line("".join(parts))
        if not line and (closing or raw.strip()):
            continue
        if number == 1 and _TITLE.match(line):
            title_page = True
        if title_page:
            title_page = bool(line)
        else:
            yield number, line
    if closing:
        raise InputSecurityError("剧本注释未闭合")


def _is_scene(line: str) -> bool:
    return bool(
        (line.startswith(".") and not line.startswith(".."))
        or _SCENE.match(line)
        or _EXTRA_SCENE.match(line)
    )


def _is_cue(line: str, following: str) -> bool:
    if not following or following.startswith(("!", "@", "#", "=", ">")) or _is_scene(following):
        return False
    candidate = _NOTE.sub("", line.removesuffix("^")).strip()
    return bool(_CUE.fullmatch(_VOICE.sub("", candidate).strip()))


def _fountain_units(text: str) -> Iterator[tuple[int, str, str]]:
    speaking = False
    lines = chain(_fountain_lines(text), [(0, "")])
    for (number, line), (_, following) in pairwise(lines):
        if not line or line.startswith("="):
            line = ""
        elif _is_scene(line):
            line = re.sub(r"#[^#]+#$", "", line.removeprefix(".")).strip()
            line = re.sub(r"^(?:I/E|EXT\.?/INT)\.?\s+", "INT./EXT. ", line, flags=re.I)
            line = scene_heading(line)
        elif line.startswith("!"):
            line = "△" + line[1:].strip()
        elif line.startswith("#"):
            line = line.lstrip("# ")
            if not _EPISODE.match(line):
                line = ""
        elif line.startswith(">"):
            line = line[1:].removesuffix("<").strip()
        elif not _EPISODE.match(line):
            if line.startswith("@") or (not speaking and _is_cue(line, following)):
                name = line.removeprefix("@").removesuffix("^").strip()
                if not name:
                    raise InputSecurityError("强制角色行缺少姓名")
                speaking = True
                yield number, "character", name
                continue
            if speaking:
                yield number, "parenthetical" if _NOTE.fullmatch(line) else "dialogue", line
                continue
        speaking = False
        yield number, "text", line


def fountain_rows(text: str) -> Iterator[Row]:
    yield from _rows(_fountain_units(text))


def _paragraphs(body: Element, ns: str) -> Iterator[Element]:
    # Deliberately avoid descendant queries: scene properties and notes can have
    # their own Content/Paragraph subtrees. Only DualDialogue carries body turns.
    for child in body:
        if child.tag == ns + "Paragraph":
            dual = child.find(ns + "DualDialogue")
            if dual is None:
                yield child
            else:
                yield from dual.iterfind(ns + "Paragraph")
        elif child.tag == ns + "DualDialogue":
            yield from child.iterfind(ns + "Paragraph")


def _fdx_units(body: Element, ns: str) -> Iterator[tuple[int, str, str]]:
    for number, p in enumerate(_paragraphs(body, ns), 1):
        kind = p.get("Type", "Action").strip().casefold()
        value = single_line("".join(run.text or "" for run in p.iterfind(ns + "Text")))
        if not value:
            continue
        if kind == "scene heading":
            value = scene_heading(value)
        elif kind == "action" and re.search(r"[:：]", value):
            value = "△" + value
        yield number, kind, value


def fdx_rows(text: str) -> Iterator[Row]:
    try:
        root: Element = safe_xml.fromstring(
            text, forbid_dtd=True, forbid_entities=True, forbid_external=True
        )
    except (DefusedXmlException, safe_xml.ParseError, ValueError, LookupError):
        raise InputSecurityError("剧本 XML 格式无效或包含禁止的声明") from None
    ns = root.tag.removesuffix("FinalDraft") if root.tag.startswith("{") else ""
    bodies = root.findall(ns + "Content")
    if root.tag != ns + "FinalDraft" or len(bodies) != 1:
        raise InputSecurityError("剧本必须包含唯一的 Final Draft 正文区域")
    yield from _rows(_fdx_units(bodies[0], ns))
