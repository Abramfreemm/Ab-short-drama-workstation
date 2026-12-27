"""Strict CSV/TSV record decoding and reusable screenplay column mapping."""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable, Iterator
from io import StringIO

from jiang_theatre.importers.screenplay import dialogue, scene_heading, single_line
from jiang_theatre.provenance import Origin, Row
from jiang_theatre.text import InputSecurityError

_ALIASES = {
    "speaker": "speaker|character|character name|role|name|who|角色|角色名|人物|人物名|姓名|说话人|发言人",
    "dialogue": "dialogue|dialog|speech|lines|台词|对白|对白内容|台词内容|对话",
    "action": "action|actions|description|动作|动作描述|画面|画面描述|描述",
    "text": "text|content|script|script text|line|正文|剧本|剧本内容|内容|文本",
    "episode": "episode|episode no|episode number|ep|ep no|集|集号|集数",
    "scene": "scene|scene heading|slugline|场景|场景标题|场景描述|场头",
    "scene_no": "scene no|scene number|场|场号|场次|场次号|场景编号|场景号",
    "location": "location|place|地点|场地",
    "time": "time|time of day|时间|时段|日夜",
    "setting": "setting|int ext|interior exterior|内外|内外景",
    "note": "parenthetical|direction|emotion|voice|括注|情绪|语气|语音|表演提示",
    "type": "type|kind|line type|类型|行类型",
    "index": "id|index|no|row no|line no|行号|序号|编号",
}
_BY_HEADER = {alias: key for key, labels in _ALIASES.items() for alias in labels.split("|")}
_BODY = {"dialogue", "action", "text"}
_NUMBER = r"(?:[0-9]{1,4}|[一二三四五六七八九十百零两]{1,8})"
_EPISODE = re.compile(
    rf"^(?:第\s*{_NUMBER}\s*[集话回期]|EP(?:ISODE)?[ ._#-]*\d{{1,4}}(?!\d))", re.I
)
_SCENE_NO = re.compile(
    r"^(?:第\s*[0-9一二三四五六七八九十百零]+\s*[场幕]|场\s*\d+|\d{1,3}[-—–.．]\d{1,3}(?!\d))"
)


def _column(cell: str) -> str:
    label = cell.lstrip("\ufeff").strip().casefold().replace("#", " no")
    return _BY_HEADER.get(re.sub(r"[\s_./\-]+", " ", label).strip(), "")


def is_script_header(cells: list[str]) -> bool:
    """Recognize candidate script tables. Ambiguous columns fail in table_records."""
    return any(_column(cell) in _BODY for cell in cells)


def _episode(value: str) -> str:
    if not value or _EPISODE.match(value):
        return value
    if re.fullmatch(_NUMBER, value):
        return f"第{value}集"
    raise InputSecurityError("表格中的集号格式无法识别")


def _scene(values: dict[str, str]) -> str:
    number, heading = values.get("scene_no", ""), values.get("scene", "")
    if not number and re.fullmatch(_NUMBER, heading):
        number, heading = heading, ""
    if number and not _SCENE_NO.match(number):
        match = re.fullmatch(rf"(?:scene[ ._#-]*)?({_NUMBER})", number, re.I)
        if not match:
            raise InputSecurityError("表格中的场号格式无法识别")
        number = f"第{match[1]}场"
    parts = [number, heading, *(values.get(k, "") for k in ("location", "time", "setting"))]
    if not number and not heading and not values.get("location") and any(parts):
        raise InputSecurityError("表格中的场景缺少场号或地点")
    title = " ".join(part for part in parts if part)
    return scene_heading(title) if title else ""


def _resolve_content(values: dict[str, str]) -> None:
    # Support both wide rows (action, dialogue) and long rows (type, text).
    content = values.get("text", "")
    row_type = values.get("type", "")
    if row_type:
        kind = _column(row_type)
        if kind not in _BODY | {"scene", "episode"}:
            raise InputSecurityError("表格行类型无法识别")
    else:
        kind = "dialogue" if values.get("speaker") else "text"
    if content and kind != "text":
        if values.get(kind):
            raise InputSecurityError("表格同一记录中存在重复的剧本内容")
        values[kind] = values.pop("text")
    if row_type and not values.get(kind):
        raise InputSecurityError("表格行类型与正文不匹配")


def table_records(records: Iterable[tuple[list[str], Origin]]) -> Iterator[Row]:
    """Map a header and split cells, retaining each supplied Origin unchanged."""
    iterator = iter(records)
    header = next(iterator, None)
    if header is None or not is_script_header(header[0]):
        raise InputSecurityError("表格缺少可识别的剧本表头")
    columns = [_column(cell) for cell in header[0]]
    if "" in columns or len(set(columns)) != len(columns):
        raise InputSecurityError("表格含未知、重复或有歧义的列，请明确剧本列名")
    previous_episode = previous_scene = ""
    has_body = False
    for cells, origin in iterator:
        if not any(cell.strip() for cell in cells):
            continue
        if len(cells) != len(columns):
            raise InputSecurityError("表格记录列数与表头不一致")
        values = dict(zip(columns, (single_line(cell) for cell in cells), strict=True))
        # A user-supplied index is metadata, never a replacement for physical provenance.
        index = values.pop("index", "")
        if index and not index.isdecimal():
            raise InputSecurityError("表格序号列只能包含数字")
        _resolve_content(values)
        episode, scene = _episode(values.get("episode", "")), _scene(values)
        if episode and episode != previous_episode:
            yield episode, origin
            previous_episode, previous_scene = episode, ""
        if scene and scene != previous_scene:
            yield scene, origin
            previous_scene = scene
        speaker, note = values.get("speaker", ""), values.get("note", "")
        if action := values.get("action"):
            yield "△" + action.lstrip("△"), origin
            has_body = True
        if speech := values.get("dialogue"):
            yield dialogue(speaker, speech, [note]), origin
            has_body = True
        elif speaker or note:
            raise InputSecurityError("角色或括注记录缺少对应的台词正文")
        if line := values.get("text"):
            yield line, origin
            has_body = True
    if not has_body:
        raise InputSecurityError("表格没有可读取的剧本正文")


def _csv_records(text: str, delimiter: str) -> Iterator[tuple[list[str], Origin]]:
    reader = csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True)
    start = 1
    try:
        for record, cells in enumerate(reader, 1):
            yield cells, Origin(start=start, end=reader.line_num, record=record)
            start = reader.line_num + 1
    except csv.Error:
        raise InputSecurityError("表格分隔或引号格式无效") from None


def table_rows(text: str, fmt: str) -> Iterator[Row]:
    if fmt not in {"csv", "tsv"}:
        raise InputSecurityError("不支持的分隔表格格式")
    yield from table_records(_csv_records(text, "," if fmt == "csv" else "\t"))
