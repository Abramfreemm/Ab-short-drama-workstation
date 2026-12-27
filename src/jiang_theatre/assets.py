"""Deterministic candidate index; occurrences are evidence, not physical identities."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from jiang_theatre.models import ContractModel
from jiang_theatre.parser import cast_names, parse_script
from jiang_theatre.provenance import SourceMap
from jiang_theatre.text import validate_script_text

Positive = Annotated[int, Field(strict=True, ge=1)]
Basis = Literal["cast", "speaker", "action", "dialogue", "direction"]


class Reference(ContractModel):
    episode: Positive
    scene: Positive
    source_line: Positive
    basis: Basis
    line_id: Positive | None = None

    @model_validator(mode="after")
    def check_link(self) -> Self:
        if (self.basis == "cast") != (self.line_id is None):
            raise ValueError("只有出场表不关联正文行 ID")
        return self


class Candidate(ContractModel):
    name: str = Field(min_length=1, max_length=40, pattern=r"\S")
    references: tuple[Reference, ...] = Field(min_length=1)


class Location(ContractModel):
    episode: Positive
    scene: Positive
    source_line: Positive
    location: str = Field(min_length=1, max_length=100, pattern=r"\S")
    time_of_day: Literal["晨", "日", "黄昏", "夜"]
    interior: StrictBool | None = None


class AssetIndex(ContractModel):
    kind: Literal["jiang-theatre-assets"]
    schema_version: Literal["1.0", "1.1"]
    source_map: SourceMap | None = None
    engine_version: str = Field(min_length=1)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_lines: Positive
    characters: tuple[Candidate, ...]
    scenes: tuple[Location, ...]
    props: tuple[Candidate, ...]

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        if (self.schema_version == "1.1") != (self.source_map is not None):
            raise ValueError("索引版本与来源映射不符")
        if self.source_map:
            self.source_map.verify(self.source_sha256, self.source_lines)
        bounds: dict[int, tuple[int, int, int]] = {}
        end = self.source_lines + 1
        for scene in reversed(self.scenes):
            if scene.scene in bounds or scene.source_line >= end:
                raise ValueError("场次编号重复或场头行越界")
            bounds[scene.scene] = (scene.episode, scene.source_line, end)
            end = scene.source_line
        links: dict[int, int] = {}
        for group, allowed in (
            (self.characters, {"cast", "speaker"}),
            (self.props, {"action", "dialogue", "direction"}),
        ):
            if len({item.name for item in group}) != len(group):
                raise ValueError("同类候选名称重复")
            for item in group:
                if len(set(item.references)) != len(item.references):
                    raise ValueError("重复的资产依据")
                for ref in item.references:
                    if ref.basis not in allowed or ref.scene not in bounds:
                        raise ValueError("依据类型或所属场次错误")
                    episode, start, stop = bounds[ref.scene]
                    if ref.episode != episode or not start <= ref.source_line < stop:
                        raise ValueError("资产依据不属于指定集场")
                    if ref.line_id is not None:
                        previous = links.setdefault(ref.line_id, ref.source_line)
                        if previous != ref.source_line or ref.line_id > ref.source_line:
                            raise ValueError("正文行 ID 与原文行号不一致")
        return self


# A deliberately small literal vocabulary. Longer expressions take priority at the same offset.
_TERMS = (
    "离婚协议书",
    "离婚协议",
    "亲子鉴定报告",
    "DNA报告",
    "鉴定报告",
    "诊断书",
    "病历",
    "合同",
    "房产证",
    "结婚证",
    "身份证",
    "护照",
    "遗嘱",
    "账本",
    "银行卡",
    "支票",
    "录取通知书",
    "智能手机",
    "手机",
    "笔记本电脑",
    "电脑",
    "录音笔",
    "监控录像",
    "U盘",
    "相机",
    "耳机",
    "车钥匙",
    "钥匙串",
    "钥匙",
    "戒指",
    "钻戒",
    "项链",
    "玉佩",
    "手表",
    "怀表",
    "眼镜",
    "信封",
    "照片",
    "日记本",
    "钱包",
    "行李箱",
    "药瓶",
    "药水",
    "药片",
    "红酒杯",
    "酒杯",
    "雨伞",
    "手电筒",
)
_CANONICAL = {term.casefold(): term for term in _TERMS}
_PROP_RE = re.compile(
    "|".join(map(re.escape, sorted(_TERMS, key=len, reverse=True)))
    + r"|(?<![A-Za-z0-9_])(?:car key|key|phone|smartphone|ring|passport|envelope|wallet|suitcase|photograph)(?![A-Za-z0-9_])",
    re.I,
)


def prop_mentions(text: str) -> Iterator[tuple[str, int, int]]:
    """Keep separate word spans even when a candidate name occurs twice on one line."""
    for match in _PROP_RE.finditer(text):
        term = match[0].casefold()
        yield _CANONICAL.get(term, term), match.start(), match.end()


def _candidates(groups: dict[str, list[Reference]]) -> tuple[Candidate, ...]:
    return tuple(Candidate(name=name, references=tuple(refs)) for name, refs in groups.items())


def extract_assets(text: str, *, source_map: SourceMap | None = None) -> AssetIndex:
    """Parse once and keep cast declarations anchored even though they are not body lines."""
    source = validate_script_text(text)
    parsed = parse_script(source, source_map=source_map)
    raw = source.split("\n")
    ignored = {row.source_line for row in parsed.ignored}
    characters: dict[str, list[Reference]] = {}
    props: dict[str, list[Reference]] = {}
    locations: list[Location] = []
    for index, scene in enumerate(parsed.scenes):
        locations.append(
            Location(
                episode=scene.episode,
                scene=scene.number,
                source_line=scene.source_line,
                location=scene.location,
                time_of_day=scene.time_of_day,
                interior=scene.interior,
            )
        )
        body = {line.source_line: line for line in scene.lines}
        end = (
            parsed.scenes[index + 1].source_line if index + 1 < len(parsed.scenes) else len(raw) + 1
        )
        for number in range(scene.source_line, end):
            if number in ignored:
                continue
            line = body.get(number)
            if line is None:
                for name in cast_names(raw[number - 1]) or ():
                    characters.setdefault(name, []).append(
                        Reference(
                            episode=scene.episode,
                            scene=scene.number,
                            source_line=number,
                            basis="cast",
                        )
                    )
                continue
            if line.speaker:
                characters.setdefault(line.speaker, []).append(
                    Reference(
                        episode=scene.episode,
                        scene=scene.number,
                        source_line=number,
                        basis="speaker",
                        line_id=line.line_id,
                    )
                )
            parts: tuple[tuple[Basis, str], ...] = (
                (line.kind, line.text),
                ("direction", line.emotion or ""),
            )
            for basis, content in parts:
                for name in dict.fromkeys(name for name, _, _ in prop_mentions(content)):
                    props.setdefault(name, []).append(
                        Reference(
                            episode=scene.episode,
                            scene=scene.number,
                            source_line=number,
                            basis=basis,
                            line_id=line.line_id,
                        )
                    )
    return AssetIndex(
        kind="jiang-theatre-assets",
        schema_version="1.1" if source_map else "1.0",
        source_map=source_map,
        engine_version=parsed.engine_version,
        source_sha256=parsed.source_sha256,
        source_lines=parsed.stats.source_lines,
        characters=_candidates(characters),
        scenes=tuple(locations),
        props=_candidates(props),
    )
