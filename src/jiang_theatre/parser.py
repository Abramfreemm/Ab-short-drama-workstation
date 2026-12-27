"""Deterministic Chinese/English screenplay parser with source-line traceability."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Literal

from jiang_theatre.models import (
    ENGINE_VERSION,
    Character,
    EpisodeInfo,
    IgnoredLine,
    ParseResult,
    ParseStats,
    Scene,
    SourceLine,
)
from jiang_theatre.provenance import SourceMap
from jiang_theatre.text import validate_script_text

LineKind = Literal["dialogue", "action"]
Voice = Literal["say", "vo"]
TimeOfDay = Literal["晨", "日", "黄昏", "夜"]
IgnoredReason = Literal["metadata", "table_of_contents", "trailer"]
Language = Literal["zh", "en", "mixed"]

_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_EPISODE_RE = re.compile(
    r"^(?:第\s*([0-9]{1,4}|[一二三四五六七八九十百零两]+)\s*[集话回期]"
    r"|EP(?:ISODE)?\s*[._#-]?\s*([0-9]{1,4}))\s*(.*)$",
    re.IGNORECASE,
)
_SCENE_CODE_RE = re.compile(r"^(\d{1,3})\s*[-—–.．]\s*(\d{1,3})(?!\d)\s*(.*)$")
_SCENE_TRAD_RE = re.compile(
    r"^(?:第\s*([0-9]{1,3}|[一二三四五六七八九十百零]+)\s*[场幕]|场\s*(\d{1,3}))\s*(.*)$"
)
_EN_SCENE_RE = re.compile(
    r"^(INT\.?|EXT\.?|INT\.?/EXT\.?)\s+(.+?)(?:\s*[-—–]\s*(DAY|NIGHT|DAWN|DUSK))?$",
    re.IGNORECASE,
)
_ZH_DIALOGUE_RE = re.compile(
    r"^([^\s：:（(【\]]{1,20})\s*(?:[（(]\s*([^）)]{1,60}?)\s*[）)])?\s*[：:]\s*(.+)$"
)
_EN_DIALOGUE_RE = re.compile(
    r"^([A-Za-z][A-Za-z .'’\-]{0,35}?)\s*(?:[（(]\s*([^）)]{1,40}?)\s*[）)])?\s*[:：]\s*(.+)$"
)
_VOICE_MARKER = r"(?<![A-Za-z])(?:V\.?O\.?|O\.?S\.?)(?![A-Za-z])"
_VOICE_NOTE = re.compile(rf"{_VOICE_MARKER}|画外|旁白|内心|心声", re.I)
_VO_RE = re.compile(
    r"^(?:搭|带|配|伴随)?\s*[（(【\[]?\s*([^\s：:（）()【】]{1,40}?)\s*(?:的)?\s*"
    rf"(?:{_VOICE_MARKER}|画外音|旁白|内心OS|内心独白|心声)\s*(?:画外音|旁白)?\s*"
    r"[）)】\]]?\s*[：:]\s*(.+)$",
    re.IGNORECASE,
)
_CAST_RE = re.compile(
    r"^(?:人物|出场人物|本场人物|登场人物|角色|Characters?)\s*[：:]\s*(.+)$", re.I
)
_TIME_RE = re.compile(
    r"清晨|早上|早晨|黎明|破晓|拂晓|正午|午后|深夜|午夜|白天|凌晨|黄昏|傍晚|日落|晚上|夜|日|晨|晚|DAY|NIGHT|DAWN|DUSK",
    re.I,
)
_META_HEADINGS = {
    "故事梗概",
    "剧情梗概",
    "内容简介",
    "作品简介",
    "故事大纲",
    "剧情大纲",
    "人物小传",
    "角色小传",
    "人物简介",
    "角色简介",
    "人物介绍",
    "人物设定",
    "角色设定",
    "人物表",
    "角色表",
    "主题立意",
    "创作说明",
    "剧本信息",
    "剧集信息",
    "基本信息",
    "分集大纲",
    "分集梗概",
    "分集简介",
    "synopsis",
    "outline",
    "logline",
    "character breakdown",
}
_STOP_SPEAKERS = {
    "时间",
    "地点",
    "剧名",
    "片名",
    "题材",
    "类型",
    "标签",
    "编剧",
    "导演",
    "简介",
    "梗概",
    "场景",
    "镜头",
    "景别",
    "运镜",
    "字幕",
    "音乐",
    "音效",
    "备注",
    "说明",
}
_TRAILER_RE = re.compile(
    r"^(?:下集预告|下期预告|精彩预告|预告片|幕后花絮|片尾彩蛋|全剧终|剧终)\s*$"
)


@dataclass(frozen=True)
class _EpisodeHead:
    number: int
    title: str


@dataclass(frozen=True)
class _SceneHead:
    number: int | None
    episode: int | None
    location: str
    time_of_day: TimeOfDay
    interior: bool | None


@dataclass
class _SceneBuilder:
    number: int
    episode: int
    source_line: int
    header: str
    location: str
    time_of_day: TimeOfDay = "日"
    interior: bool | None = None
    cast: list[str] = field(default_factory=list)
    lines: list[SourceLine] = field(default_factory=list)

    def freeze(self) -> Scene:
        return Scene(
            number=self.number,
            episode=self.episode,
            source_line=self.source_line,
            header=self.header,
            location=self.location,
            time_of_day=self.time_of_day,
            interior=self.interior,
            cast=tuple(dict.fromkeys(self.cast)),
            lines=tuple(self.lines),
        )


def _chinese_number(value: str) -> int:
    if value.isdigit():
        return int(value)
    digits = {
        "零": 0,
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
    }
    if value == "十":
        return 10
    total = 0
    current = 0
    for char in value:
        if char in digits:
            current = digits[char]
        elif char == "十":
            total += (current or 1) * 10
            current = 0
        elif char == "百":
            total += (current or 1) * 100
            current = 0
    return total + current


def _episode_head(text: str) -> _EpisodeHead | None:
    if len(text) > 80 or re.search(r"[。！？；]", text):
        return None
    match = _EPISODE_RE.match(text)
    if not match:
        return None
    raw_number = match.group(1) or match.group(2)
    if not raw_number:
        return None
    number = _chinese_number(raw_number)
    if not 1 <= number <= 9999:
        return None
    title = match.group(3).strip(" \t:：·-—–,，、.。*_=|｜")
    return _EpisodeHead(number=number, title=title)


def _normalize_time(text: str) -> TimeOfDay:
    if re.search(r"清晨|早上|早晨|黎明|破晓|拂晓|晨|DAWN", text, re.I):
        return "晨"
    if re.search(r"黄昏|傍晚|日落|DUSK", text, re.I):
        return "黄昏"
    if re.search(r"深夜|凌晨|午夜|晚上|夜|晚|NIGHT", text, re.I):
        return "夜"
    return "日"


def _scene_head(text: str) -> _SceneHead | None:
    if not text or len(text) > 120 or text.startswith(("（", "(", "【", "[")):
        return None
    if re.match(r"^\d{4}[-—–.．]\d{1,2}[-—–.．]\d{1,2}\b", text):
        return None

    en_match = _EN_SCENE_RE.match(text)
    if en_match:
        prefix, place, explicit_time = en_match.groups()
        timing = explicit_time or place
        return _SceneHead(
            number=None,
            episode=None,
            location=place.strip()[:100] or "未标注场景",
            time_of_day=_normalize_time(timing),
            interior=not prefix.upper().startswith("EXT"),
        )

    episode: int | None = None
    number: int | None = None
    rest = ""
    code_match = _SCENE_CODE_RE.match(text)
    trad_match = _SCENE_TRAD_RE.match(text)
    if code_match:
        raw_ep, raw_scene, rest = code_match.groups()
        episode, number = int(raw_ep), int(raw_scene)
        if rest and not re.match(r"^(?:[：:、，,·\s]|内|外|日|夜|晨|晚|清|黄|深|凌)", rest):
            return None
    elif trad_match:
        raw_number = trad_match.group(1) or trad_match.group(2)
        number = _chinese_number(raw_number or "1")
        rest = trad_match.group(3)
    elif re.match(
        r"^(?:内景|外景|场景|[内外](?=[\s:：·\-—–]))\s*[:：·\-—–]?\s*\S+", text
    ) or re.fullmatch(r"[内外][^：:，。！？]{1,40}\s+(?:日|夜|晨|黄昏|傍晚)", text):
        rest = text
    else:
        return None

    rest = rest.lstrip(" ：:、，,·\t")
    # Treat temporal markers as tokens; the 夜 in 夜市 and 日 in 日月潭 are names.
    labels = re.split(r"[\s·:：,，、/（()）\-—–]+", rest)
    timing = next((label for label in reversed(labels) if _TIME_RE.fullmatch(label)), "")
    if not timing:
        compact = re.search(r"(?:^|\s)(?:[内外雨雪]([晨日夜晚])|([晨日夜晚])[内外])(?=\s|$)", rest)
        timing = (compact[1] or compact[2]) if compact else "日"
    time_of_day = _normalize_time(timing)
    interior: bool | None = None
    if rest.startswith(("内", "外")) and not rest.startswith("内外"):
        interior = rest.startswith("内")
    elif re.search(r"内景|(?:^|\s)[晨日夜晚]?内(?:\s|$)", rest):
        interior = True
    elif re.search(r"外景|(?:^|\s)[晨日夜晚]?外(?:\s|$)", rest):
        interior = False

    place = re.sub(r"[（(].*?[）)]", "", rest).strip()
    place = re.sub(r"^(?:内景|外景|场景|内|外)\s*[:：·\-—–]?\s*", "", place)
    place = re.sub(
        r"^(?:清晨|早上|早晨|白天|凌晨|黄昏|傍晚|日落|深夜|日夜|日|夜|晨|晚)(?=$|[\s/、,，·]|[内外]\s)\s*[/、,，·]?\s*",
        "",
        place,
    )
    place = re.sub(r"^(?:内景|外景|内外|内|外)(?=$|[\s/、,，·])\s*[/、,，·]?\s*", "", place)
    tokens = [token for token in re.split(r"[\s\u3000]+", place.strip(" ·-—–,，、.。")) if token]
    while tokens and (
        _TIME_RE.fullmatch(tokens[-1]) or tokens[-1] in {"内", "外", "内景", "外景", "内外"}
    ):
        tokens.pop()
    location = " ".join(tokens).strip(" ·-—–,，、.。") or "未标注场景"
    if location in {"日", "夜", "晨", "黄昏"}:
        location = "未标注场景"
    return _SceneHead(number, episode, location[:100], time_of_day, interior)


def _valid_speaker(name: str) -> bool:
    compact = name.strip()
    return (
        bool(compact)
        and compact not in _STOP_SPEAKERS
        and not compact.isdigit()
        and len(compact) <= 40
    )


def cast_names(text: str) -> tuple[str, ...] | None:
    """Return explicitly listed characters, or None for a non-cast line."""
    match = _CAST_RE.match(text.strip())
    if not match:
        return None
    names = (name.strip() for name in re.split(r"[/、,，;；]", match.group(1)))
    return tuple(dict.fromkeys(name for name in names if _valid_speaker(name)))


def _classify_line(text: str) -> tuple[LineKind, str, str | None, str | None, Voice]:
    if re.match(r"^[△▲◆●○□■▽▼◇★☆]", text):
        return "action", text.lstrip("△▲◆●○□■▽▼◇★☆· ") or text, None, None, "say"
    vo_match = _VO_RE.match(text)
    if vo_match:
        speaker, dialogue = vo_match.groups()
        if _valid_speaker(speaker):
            return "dialogue", dialogue.strip(), speaker, "画外音", "vo"
    if text.startswith(("（", "(", "【", "[")) and text.endswith(("）", ")", "】", "]")):
        return "action", text, None, None, "say"

    zh_match = _ZH_DIALOGUE_RE.match(text)
    if (
        zh_match
        and _valid_speaker(zh_match.group(1))
        and not re.search(r"[A-Za-z]", zh_match.group(1))
    ):
        speaker, emotion, dialogue = zh_match.groups()
        voice: Voice = "vo" if emotion and _VOICE_NOTE.search(emotion) else "say"
        return "dialogue", dialogue.strip(), speaker.strip(), emotion, voice

    en_match = _EN_DIALOGUE_RE.match(text)
    if en_match and _valid_speaker(en_match.group(1)):
        speaker, emotion, dialogue = en_match.groups()
        words = speaker.split()
        if len(words) <= 4 and (speaker.isupper() or all(word[:1].isupper() for word in words)):
            voice = "vo" if emotion and _VOICE_NOTE.search(emotion) else "say"
            return "dialogue", dialogue.strip(), speaker.strip(), emotion, voice
    return "action", text.lstrip("· ") or text, None, None, "say"


def _meta_heading(text: str) -> str | None:
    if _CAST_RE.match(text):
        return None
    candidate = re.sub(r"^[\s#*·•—–_【\[（(]+|[\s#*·•—–_】\]）)]+$", "", text)
    candidate = re.sub(
        r"^(?:[0-9一二三四五六七八九十]{1,3}|[IVXLC]{1,6})\s*[、.．)）]\s*",
        "",
        candidate,
        flags=re.I,
    )
    candidate = candidate.split("：", 1)[0].split(":", 1)[0].strip().lower()
    return candidate if candidate in _META_HEADINGS else None


def _looks_bio_entry(text: str) -> bool:
    match = re.match(r"^[^\s：:（(【\[]{1,20}\s*[：:]\s*(\S.*)$", text)
    if not match:
        return False
    body = match.group(1).strip()
    if len(body) > 100 or re.search(r"[“”「」『』\"]", body):
        return False
    return bool(
        re.search(r"\d{1,3}\s*岁|性格|身份|职业|出身|设定|背景|关系|年龄|外貌|特点|简介", body)
        or re.match(r"^(?:男|女)\s*[，,、]", body)
    )


def _ignored_lines(lines: list[str]) -> dict[int, IgnoredReason]:
    """Conservatively remove metadata, consecutive episode TOCs, and terminal trailers."""

    ignored: dict[int, IgnoredReason] = {}
    active_meta = False
    # A cast declaration or action can start the story before any numbered scene.
    body_markers = {"正文", "剧本正文", "正文开始"}
    first_body = next(
        (
            i
            for i, raw in enumerate(lines, 1)
            if _episode_head(raw.strip())
            or _scene_head(raw.strip())
            or raw.strip() in body_markers
            or _CAST_RE.match(raw.strip())
            or raw.lstrip().startswith(("△", "▲"))
        ),
        0,
    )
    bio_block = False
    anchors = 0
    candidate: dict[int, IgnoredReason] = {}
    max_metadata = max(10, len(lines) // 2)
    for index, raw in enumerate(lines, start=1):
        text = raw.strip()
        if not text:
            continue
        if index == first_body:
            active_meta = False
            anchors += 1
            if text in body_markers:
                candidate[index] = "metadata"
            continue
        if bio_block and index < first_body:
            # A blank paragraph followed by speech can be an unnumbered cold open.
            if (
                not lines[index - 2].strip()
                and _classify_line(text)[0] == "dialogue"
                and not _looks_bio_entry(text)
            ):
                bio_block = False
                active_meta = False
            else:
                candidate[index] = "metadata"
                continue
        heading = _meta_heading(text)
        if index < first_body and heading in {"人物小传", "角色小传", "character breakdown"}:
            bio_block = True
            anchors += 1
            candidate[index] = "metadata"
            continue
        if heading and len(candidate) < max_metadata:
            active_meta = True
            candidate[index] = "metadata"
            continue
        is_anchor = bool(_episode_head(text) or _scene_head(text))
        if not is_anchor and not _CAST_RE.match(text):
            kind, *_ = _classify_line(text)
            is_anchor = kind == "dialogue"
        if active_meta and is_anchor and _looks_bio_entry(text):
            is_anchor = False
        if active_meta:
            if is_anchor:
                active_meta = False
                anchors += 1
            elif len(candidate) < max_metadata:
                candidate[index] = "metadata"
                continue
    if anchors or len(candidate) <= 3:
        ignored.update(candidate)

    meaningful = [i for i, raw in enumerate(lines, start=1) if raw.strip() and i not in ignored]
    for position, index in enumerate(meaningful[:-1]):
        if _episode_head(lines[index - 1].strip()) and _episode_head(
            lines[meaningful[position + 1] - 1].strip()
        ):
            ignored[index] = "table_of_contents"

    later_scene = False
    for index in reversed(meaningful):
        text = lines[index - 1].strip()
        if _scene_head(text):
            later_scene = True
        if _TRAILER_RE.match(text) and not later_scene:
            for trailing in meaningful:
                if trailing >= index:
                    ignored[trailing] = "trailer"
            break
    return ignored


def _language_of(text: str) -> Language:
    has_cjk = bool(_CJK_RE.search(text))
    english_dialogues = len(re.findall(r"^[A-Z][A-Z .'’\-]{1,35}\s*:\s*\S", text, re.M))
    if has_cjk and english_dialogues >= 2:
        return "mixed"
    return "zh" if has_cjk else "en"


def parse_script(text: str, *, source_map: SourceMap | None = None) -> ParseResult:
    """Parse text without I/O, network, wall-clock time, or global mutable state."""

    source = validate_script_text(text)
    raw_lines = source.split("\n")
    source_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()
    if source_map:
        source_map.verify(source_hash, len(raw_lines))
    is_subtitle = source_map is not None and source_map.format in {"srt", "vtt", "ass", "ssa"}
    ignored = {} if is_subtitle else _ignored_lines(raw_lines)
    explicit_episode_lines = [
        i
        for i, raw in enumerate(raw_lines, start=1)
        if i not in ignored and _episode_head(raw.strip())
    ]
    code_episodes = {
        head.episode
        for i, raw in enumerate(raw_lines, start=1)
        if i not in ignored and (head := _scene_head(raw.strip())) and head.episode
    }
    episode_by_code = len(explicit_episode_lines) <= 1 and len(code_episodes) >= 2

    scenes: list[_SceneBuilder] = []
    current_scene: _SceneBuilder | None = None
    current_episode = 1
    line_id = 0
    episode_order: list[int] = []
    episode_titles: dict[int, str] = {}
    episode_sources: dict[int, int] = {}

    def register_episode(number: int, source_line: int, title: str = "") -> None:
        if number not in episode_sources:
            episode_order.append(number)
            episode_sources[number] = source_line
        if title and not episode_titles.get(number):
            episode_titles[number] = title

    character_first: dict[str, int] = {}

    def ensure_scene(source_line: int) -> _SceneBuilder:
        nonlocal current_scene
        if current_scene is None or current_scene.episode != current_episode:
            current_scene = _SceneBuilder(
                number=len(scenes) + 1,
                episode=current_episode,
                source_line=source_line,
                header="开篇（无场次标头）",
                location="未标注场景",
            )
            scenes.append(current_scene)
            register_episode(current_episode, source_line)
        return current_scene

    for source_line, raw in enumerate(raw_lines, start=1):
        text = raw.strip()
        if not text or source_line in ignored:
            continue

        episode_head = _episode_head(text)
        scene_text = text
        if episode_head:
            current_episode = episode_head.number
            register_episode(current_episode, source_line, episode_head.title)
            current_scene = None
            possible_scene = _scene_head(episode_head.title)
            if possible_scene:
                scene_text = episode_head.title
            else:
                continue

        scene_head = _scene_head(scene_text)
        if scene_head:
            if episode_by_code and scene_head.episode:
                current_episode = scene_head.episode
                register_episode(current_episode, source_line)
            current_scene = _SceneBuilder(
                number=len(scenes) + 1,
                episode=current_episode,
                source_line=source_line,
                header=scene_text,
                location=scene_head.location,
                time_of_day=scene_head.time_of_day,
                interior=scene_head.interior,
            )
            scenes.append(current_scene)
            register_episode(current_episode, source_line)
            continue

        scene = ensure_scene(source_line)
        listed = cast_names(text)
        if listed is not None:
            scene.cast.extend(listed)
            for name in listed:
                character_first.setdefault(name, source_line)
            continue

        kind, content, speaker, emotion, voice = _classify_line(text)
        # A timed utterance need not have a speaker. Keep explicit stage directions as actions.
        if (
            is_subtitle
            and kind == "action"
            and not text.startswith(("(", "（", "【", "[", "△", "▲", "♪", "♫"))
        ):
            kind = "dialogue"
        line_id += 1
        scene.lines.append(
            SourceLine(
                line_id=line_id,
                source_line=source_line,
                kind=kind,
                text=content,
                speaker=speaker,
                emotion=emotion,
                voice=voice,
            )
        )
        if speaker:
            character_first.setdefault(speaker, source_line)
            scene.cast.append(speaker)

    frozen_scenes = tuple(builder.freeze() for builder in scenes)
    episodes = tuple(
        EpisodeInfo(
            number=number,
            title=episode_titles.get(number, ""),
            source_line=episode_sources[number],
            scene_numbers=tuple(
                frozen_scene.number
                for frozen_scene in frozen_scenes
                if frozen_scene.episode == number
            ),
        )
        for number in episode_order
        if any(frozen_scene.episode == number for frozen_scene in frozen_scenes)
        or number in episode_titles
    )

    character_count: dict[str, int] = {}
    character_scenes: dict[str, set[int]] = {}
    for frozen_scene in frozen_scenes:
        for name in frozen_scene.cast:
            character_scenes.setdefault(name, set()).add(frozen_scene.number)
        for line in frozen_scene.lines:
            if line.speaker and line.kind == "dialogue":
                character_count[line.speaker] = character_count.get(line.speaker, 0) + 1
    characters = tuple(
        Character(
            name=name,
            dialogue_count=character_count.get(name, 0),
            first_source_line=character_first[name],
            scene_numbers=tuple(sorted(character_scenes[name])),
        )
        for name in sorted(character_first, key=lambda item: (character_first[item], item))
    )

    ignored_models = tuple(
        IgnoredLine(source_line=index, reason=reason, text=raw_lines[index - 1].strip()[:500])
        for index, reason in sorted(ignored.items())
    )
    body_count = sum(bool(raw.strip()) for raw in raw_lines) - len(ignored_models)
    warnings: list[str] = []
    if not frozen_scenes:
        warnings.append("未识别到正文场景")
    if not any(
        line.kind == "dialogue" for frozen_scene in frozen_scenes for line in frozen_scene.lines
    ):
        warnings.append("未识别到台词，结果将全部按动作行处理")

    return ParseResult(
        engine_version=ENGINE_VERSION,
        source_sha256=source_hash,
        language=_language_of(source),
        has_episodes=bool(explicit_episode_lines) or episode_by_code,
        episodes=episodes,
        scenes=frozen_scenes,
        characters=characters,
        ignored=ignored_models,
        stats=ParseStats(
            source_lines=len(raw_lines),
            body_lines=max(0, body_count),
            parsed_lines=line_id,
            ignored_lines=len(ignored_models),
        ),
        warnings=tuple(warnings),
    )
