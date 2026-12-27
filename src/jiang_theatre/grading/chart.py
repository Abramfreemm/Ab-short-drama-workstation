"""Standalone scene score, drawn from fragment end values, not light measurements."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from itertools import pairwise

_LEFT, _RIGHT = 144, 1464
_TOP, _BOTTOM = 176, 576
_INK, _MUTED = "#19333e", "#506670"
_START = (32, 28, 16)
# Distinct patterns keep coincident lines visible and survive monochrome printing.
_SERIES = (("张力", "#0069a5", ""), ("压迫", "#b84900", "14 9"), ("亲密", "#00765d", "2 8"))


@dataclass(frozen=True, slots=True)
class ChartSample:
    frame_id: int
    shot_id: int
    group_id: int
    start_ms: int
    end_ms: int
    tension: int
    pressure: int
    intimacy: int
    peak: bool
    accent: bool
    manual: bool
    dark: bool


def _caption(title: str) -> str:
    # Bound both the visible heading and the accessible name, even for a script pasted as title.
    text = ""
    for c in title:
        if c.isspace():
            if text and not text.endswith(" "):
                text += " "
        elif c.isprintable():  # excludes controls, surrogates and U+FFFE/U+FFFF
            text += c
        if len(text) > 20:
            return text[:19].rstrip() + "…"
    return text.rstrip()


def _clock(ms: int) -> str:
    minutes, rest = divmod(ms, 60_000)
    return f"{minutes:02d}:{rest // 1000:02d}.{rest % 1000:03d}"


def _num(x: float) -> str:
    return f"{x:.6f}".rstrip("0").rstrip(".")


def _text(
    x: float, y: int, text: str, size: int = 18, *, align: str = "middle", bold: bool = False
) -> str:
    style = f'fill="{_INK}" font-weight="700"' if bold else f'fill="{_MUTED}"'
    return f'<text x="{_num(x)}" y="{y}" font-size="{size}" text-anchor="{align}" {style}>{escape(text)}</text>'


def _y(value: int) -> int:
    return _BOTTOM - value * (_BOTTOM - _TOP) // 100


def _diamond(x: float, y: int) -> str:
    return f'<path d="M{_num(x)} {y - 9}l9 9 -9 9 -9 -9Z" fill="{_INK}" stroke="white" stroke-width="2"/>'


def _groups(
    out: list[str], groups: list[int], samples: tuple[ChartSample, ...], xs: list[float]
) -> None:
    # Every boundary gets a tick. Thin out labels and long rules independently so
    # hundreds of short groups cannot turn the plot into a curtain of lines.
    out.append(_text(_LEFT - 48, 142, "生成组", 17, align="end"))
    ticks = []
    last_label = last_rule = 0.0
    for start, stop in pairwise([*groups, len(samples)]):
        x = xs[start]
        ticks.append(f"M{_num(x)} 150v12")
        if x - last_rule >= 44 and _RIGHT - x >= 44:
            out.append(
                f'<path d="M{_num(x)} {_TOP}V{_BOTTOM}" stroke="#adbcc1" stroke-dasharray="5 6"/>'
            )
            last_rule = x
        center = (x + xs[stop]) / 2
        if center - last_label >= 92:
            out.append(_text(center, 142, f"G{samples[start].group_id}", 17, bold=True))
            last_label = center
    out.append(
        f'<path d="M{_LEFT} 156H{_RIGHT}{"".join(ticks)}M{_RIGHT} 150v12" stroke="#82999f" fill="none"/>'
    )


def _tracks(out: list[str], samples: tuple[ChartSample, ...], xs: list[float]) -> int:
    # These are annotations of *fragments*, never inferred switch times. Each has
    # its own lane so that a manual intervention and an accent can coexist.
    y = _BOTTOM
    for field, name, color in (
        ("manual", "人工调节", "#70529a"),
        ("accent", "强调", "#ab6600"),
        ("dark", "含暗态", "#334650"),
    ):
        spans = []
        for i, sample in enumerate(samples):
            if getattr(sample, field):
                # A hairline remains visible for subpixel fragments, inside the plot.
                x = min(xs[i], _RIGHT - 1)
                spans.append(f"M{_num(x)} {y + 34}H{_num(max(xs[i + 1], x + 1))}")
        if spans:
            y += 34
            out.append(_text(_LEFT - 26, y + 6, name, 17, align="end"))
            out.append(f'<path d="M{_LEFT} {y}H{_RIGHT}" stroke="#dce4e6" stroke-width="2"/>')
            out.append(
                f'<path id="{field}" d="{"".join(spans)}" fill="none" stroke="{color}" stroke-width="10"/>'
            )
    return y


def _ticks(samples: tuple[ChartSample, ...], xs: list[float]) -> list[int]:
    """Reserve both ends; when labels would collide prefer an annotated fragment."""
    selected = [0]
    digits = max(len(str(s.frame_id)) + len(str(s.shot_id)) for s in samples)
    gap = max(152, 58 + 12 * digits, 12 * len(_clock(samples[-1].end_ms)))
    for i, s in enumerate(samples, 1):
        if _RIGHT - xs[i] < gap:
            break
        if xs[i] - xs[selected[-1]] >= gap:
            selected.append(i)
        elif len(selected) > 1:
            prev = samples[selected[-1] - 1]
            if (s.accent, s.peak, s.manual, s.dark) > (
                prev.accent,
                prev.peak,
                prev.manual,
                prev.dark,
            ):
                selected[-1] = i
    return [*selected, len(samples)]


def render_chart(samples: tuple[ChartSample, ...], *, scene: int, title: str) -> str:
    """Render a continuous scene on the original millisecond clock without resampling it."""
    if not samples:
        raise ValueError("空场没有可绘制的原文片")
    if type(scene) is not int or scene < 1:
        raise ValueError("场次应为正整数")
    origin = cursor = samples[0].start_ms
    groups: list[int] = []
    values = [_START]
    for i, s in enumerate(samples):
        if any(type(n) is not int or n < 1 for n in (s.group_id, s.shot_id, s.frame_id)):
            raise ValueError("组、镜与原文片编号应为正整数")
        if (
            type(s.start_ms) is not int
            or type(s.end_ms) is not int
            or not 0 <= cursor == s.start_ms < s.end_ms
        ):
            raise ValueError("原文片时码必须连续且递增")
        cursor = s.end_ms
        axes = (s.tension, s.pressure, s.intimacy)
        if any(type(n) is not int or not 0 <= n <= 100 for n in axes):
            raise ValueError("情绪三轴应为 0–100 的整数")
        values.append(axes)
        if not i or s.group_id != samples[i - 1].group_id:
            groups.append(i)
    duration = cursor - origin
    xs = [float(_LEFT)]
    xs.extend(_LEFT + (s.end_ms - origin) * (_RIGHT - _LEFT) / duration for s in samples)
    heading = f"场 {scene}　{_caption(title)}".rstrip()
    summary = f"{len(groups)} 组　{len(samples)} 片　/　{duration // 1000}.{duration % 1000:03d} 秒"
    out = [
        _text(56, 43, "匠之剧场　/　情绪曲线", align="start"),
        _text(1544, 43, summary, align="end"),
        _text(54, 94, heading, 30, align="start", bold=True),
        '<path d="M56 115H1544" stroke="#d4dee0"/>',
        f'<rect x="{_LEFT}" y="{_TOP}" width="{_RIGHT - _LEFT}" height="{_BOTTOM - _TOP}" fill="white"/>',
    ]
    for score in range(0, 101, 20):
        y = _y(score)
        out.append(_text(_LEFT - 26, y + 6, str(score), align="end"))
        out.append(f'<path d="M{_LEFT} {y}H{_RIGHT}" stroke="#dce4e6"/>')
    _groups(out, groups, samples, xs)
    for k, (name, color, dash) in enumerate(_SERIES):
        legend_x = 874 + k * 166
        style = f'stroke="{color}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" fill="none"'
        if dash:
            style += f' stroke-dasharray="{dash}"'
        out.append(f'<path d="M{legend_x} 84h64" {style}/>')
        out.append(_text(legend_x + 78, 91, name, 20, align="start", bold=True))
        points = " ".join(f"{_num(xp)},{_y(v[k])}" for xp, v in zip(xs, values, strict=True))
        out.append(f'<polyline points="{points}" {style}><title>{name}</title></polyline>')
    peaks: list[int] = []
    count = 0
    for i, s in enumerate(samples, 1):
        if s.peak:
            count += 1
            if not peaks or xs[i] - xs[peaks[-1]] >= 20:
                peaks.append(i)
            elif max(values[i]) > max(values[peaks[-1]]):
                peaks[-1] = i
    out.append(_diamond(1390, 84))
    out.append(_text(1412, 91, f"峰值 {count}", 20, align="start", bold=True))
    for i in peaks:
        out.append(_diamond(xs[i], _y(max(values[i]))))
    base = _tracks(out, samples, xs)
    for i in _ticks(samples, xs):
        x = xs[i]
        sample = samples[i - 1] if i else None
        label = f"F{sample.frame_id} · C{sample.shot_id}" if sample else "场首"
        out.append(f'<path d="M{_num(x)} {base + 9}v10" stroke="#82999f"/>')
        out.append(_text(x, base + 43, label, bold=True))
        out.append(_text(x, base + 69, _clock(sample.end_ms if sample else origin), 17))
        out.append(_text(x, base + 95, " / ".join(map(str, values[i])), 17))
    out.extend(
        [
            f'<path d="M56 {base + 119}H1544" stroke="#d4dee0"/>',
            _text(
                56,
                base + 153,
                "F 原文片 · C 摄影镜　/　折线连接片尾值，依次为张力、压迫、亲密。",
                17,
                align="start",
            ),
            _text(1544, base + 153, "情绪强度为创作参考，不是测光结果。", 17, align="end"),
        ]
    )
    height = base + 182
    if any(s.dark for s in samples):
        out.append(
            _text(
                56,
                base + 182,
                "暗态标记为涉及黑场或主光待核的原文片，非持续时间。",
                17,
                align="start",
            )
        )
        height += 29
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="{height}" viewBox="0 0 1600 {height}" role="img" aria-labelledby="title desc" xml:lang="zh-CN">',
            f'<title id="title">{escape(heading)} · 情绪曲线</title>',
            f'<desc id="desc">{summary}。横轴为原时码，纵轴为情绪强度 0–100。密集处抽标组号和片号，相邻峰值标高者。</desc>',
            '<rect width="100%" height="100%" fill="#f6f7f5"/>',
            '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif">',
            *out,
            "</g></svg>",
            "",
        ]
    )
