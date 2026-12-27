"""Read-only application API and evidence-first Markdown view of the same plan."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from html import escape

from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.beats.contracts import BeatPlan, ShotLink
from jiang_theatre.beats.engine import build_beat_plan
from jiang_theatre.beats.signals import LABELS, PRIORITY
from jiang_theatre.models import EngineOptions, ExportEnvelope, ParseResult
from jiang_theatre.parser import parse_script
from jiang_theatre.pipeline import generate
from jiang_theatre.provenance import SourceMap, digest

_REASONS = {
    "scene_start": "新场",
    "speaker_change": "换人或未署名",
    "mode_change": "动作或声音方式变化",
    "turn": "转折信号",
    "limit": "连续行上限",
}


def analyze_beats(
    source: str | ParseResult,
    *,
    source_map: SourceMap | None = None,
    options: EngineOptions | None = None,
    result: ExportEnvelope | None = None,
    pack: AssetPack | None = None,
) -> BeatPlan:
    parsed = parse_script(source, source_map=source_map) if isinstance(source, str) else source
    return build_beat_plan(parsed, source_map=source_map, options=options, result=result, pack=pack)


@dataclass(frozen=True, slots=True)
class BeatAnalysis:
    """In-memory view. The plan and the original result have separate file contracts."""

    plan: BeatPlan
    result: ExportEnvelope

    def __post_init__(self) -> None:
        self.plan.verify_parse(self.result.result.parse, self.result.source_map)
        board = self.result.result.storyboard
        if self.plan.options != board.options or self.plan.storyboard_digest != digest(
            board.model_dump_json(exclude_none=True)
        ):
            raise ValueError("节拍计划未关联这份分镜结果")
        actual = tuple(
            (seg.segment_id, shot.shot_id, shot.line_ids)
            for seg in board.segments
            for shot in seg.shots
        )
        if actual != tuple(
            (link.segment_id, link.shot_id, link.line_ids) for link in self.plan.shots
        ):
            raise ValueError("节拍计划的逐镜引用与结果不一致")

    def shots_for_lines(self, *source_lines: int) -> tuple[ShotLink, ...]:
        """Select shots by canonical source positions, never by coincidentally equal body IDs."""
        lookup = {number: i for i, number in enumerate(self.plan.source_body_lines, 1)}
        if any(number not in lookup for number in source_lines):
            raise ValueError("行号不属于叙事正文")
        wanted = {lookup[n] for n in source_lines}
        return tuple(shot for shot in self.plan.shots if not wanted.isdisjoint(shot.line_ids))


def analyze_pipeline(
    source: str,
    *,
    source_map: SourceMap | None = None,
    options: EngineOptions | None = None,
    pack: AssetPack | None = None,
) -> BeatAnalysis:
    """Run the unmodified storyboard engine once and join its output to a sidecar plan."""
    production = generate(
        source, options or (pack.options if pack else None), source_map=source_map
    )
    result = ExportEnvelope(
        result=production, source_map=source_map, schema_version="1.1" if source_map else "1.0"
    )
    plan = build_beat_plan(production.parse, source_map=source_map, result=result, pack=pack)
    return BeatAnalysis(plan, result)


def beat_totals(plan: BeatPlan) -> tuple[tuple[str, int], ...]:
    counts: Counter[str] = Counter()
    for unit in plan.units:
        for beat in unit.beats:
            counts[beat.kind] += beat.count
    return tuple((tag, counts[tag]) for tag in PRIORITY if counts[tag])


def _cell(value: str) -> str:
    result = escape(" ".join(value.split()))
    for symbol in ("\\", "|", "`", "[", "]", "*", "_", "~"):
        result = result.replace(symbol, "\\" + symbol)
    return result


def beats_markdown(plan: BeatPlan) -> str:
    by_unit: dict[str, list[str]] = defaultdict(list)
    for shot in plan.shots:
        for key in shot.unit_ids:
            by_unit[key].append(str(shot.shot_id))
    totals = "、".join(f"{LABELS[tag]} {n}" for tag, n in beat_totals(plan)) or "未命中明确线索"
    output = [
        "# 剧情节拍与叙事单元",
        "",
        f"{len(plan.episodes)} 集 · {len(plan.scenes)} 场 · {len(plan.units)} 单元 · {len(plan.source_body_lines)} 行正文"
        + (f" · {len(plan.shots)} 镜" if plan.shots else ""),
        "",
        f"规则命中：{totals}。同一行可命中多个标签；命中次数不代表剧情事件数。",
        "",
        "秒数是未拟合的自然估时，不是最终镜头时长。表中仅预览正文，完整台词与精确偏移保存在节拍计划中。",
    ]
    if plan.pack_digest:
        output.extend(["", "资产卡来自对应分镜的候选清单，不代表每张卡都在画面中出现。"])
    output.extend(f"\n> {_cell(message)}" for message in plan.warnings)
    titles = {e.number: e.title for e in plan.episodes}
    cursor = 0
    for scene in plan.scenes:
        title = f"第 {scene.episode} 集 {_cell(titles[scene.episode])}".rstrip()
        output.extend(["", f"## {title} · 场 {scene.scene} · {_cell(scene.header)}", ""])
        if not scene.body_count:
            output.append("该场没有正文。")
            continue
        output.extend(
            [
                "| 单元 | 拆分依据 | 规范行 | 主节拍 | 正文预览 | 首次命中与计数 | 自然秒 | 关联镜头 |",
                "|---|---|---|---|---|---|---:|---|",
            ]
        )
        while cursor < len(plan.units) and plan.units[cursor].scene == scene.scene:
            unit = plan.units[cursor]
            row = unit.lines[0]
            who = (
                "动作"
                if row.kind == "action"
                else (row.speaker or "未署名") + ("（画外音）" if row.voice == "vo" else "")
            )
            preview = " ".join(line.text for line in unit.lines)
            if len(preview) > 90:
                preview = preview[:89] + "…"
            evidence = (
                "；".join(
                    f"{b.source_line}行{'括注' if b.field == 'emotion' else ''} {LABELS[b.kind]}「{_cell(b.excerpt)}」×{b.count}"
                    for b in unit.beats
                )
                or "—"
            )
            output.append(
                f"| {unit.unit_id} | {_REASONS[unit.boundary]} | {','.join(map(str, unit.source_lines))} | {LABELS[unit.primary]} "
                f"| {_cell(who)}：{_cell(preview)} | {evidence} | {unit.estimated_seconds:.1f} | {', '.join(by_unit[unit.unit_id]) or '—'} |"
            )
            cursor += 1
    if plan.shots:
        output.extend(
            [
                "",
                "## 分镜对照",
                "",
                "| 镜头 | 分段 | 单元 | 正文 ID | 资产卡 ID |",
                "|---|---|---|---|---|",
            ]
        )
        output.extend(
            f"| {s.shot_id} | {s.segment_id} | {', '.join(s.unit_ids)} | {', '.join(map(str, s.line_ids))} | {', '.join(_cell(c) for c in s.card_ids) or '—'} |"
            for s in plan.shots
        )
    return "\n".join(output) + "\n"
