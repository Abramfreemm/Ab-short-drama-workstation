"""Static, print-friendly reference strips. No script content, fonts, links or remote resources."""

from __future__ import annotations

from collections.abc import Sequence
from html import escape

from jiang_theatre.visual.profiles import PRESETS, StyleProfile
from jiang_theatre.visual.report import CONTRAST, DEPTH, MEDIUM, TEXTURE


def style_palette_svg(profiles: Sequence[StyleProfile] | None = None) -> str:
    rows = tuple(PRESETS.values()) if profiles is None else tuple(profiles)
    if not 1 <= len(rows) <= 32:
        raise ValueError("色板图需要 1–32 套风格")
    height = 174 + len(rows) * 112
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1140 {height}" width="1140" height="{height}" role="img" aria-labelledby="title desc">',
        '<title id="title">匠之剧场 · 视觉风格参考色板</title>',
        '<desc id="desc">每行从左至右为主色、辅色和强调色，仅供未指定区域参考。</desc>',
        '<rect width="100%" height="100%" fill="#FAF8F1"/>',
        '<g font-family="Microsoft YaHei, PingFang SC, sans-serif" fill="#192F36">',
        '<text x="48" y="52" font-size="29" font-weight="bold">视觉风格参考色板</text>',
        '<text x="48" y="88" font-size="16" fill="#52656B">配置名称与指纹</text>',
    ]
    for x, caption in zip((500, 700, 900), ("主色", "辅色", "强调色"), strict=True):
        out.append(f'<text x="{x}" y="88" font-size="16">{caption}</text>')
    for i, row in enumerate(rows):
        s = StyleProfile.model_validate(row)
        y = 106 + 112 * i
        name = s.name if len(s.name) <= 17 else s.name[:16] + "…"
        out.extend(
            [
                f'<g transform="translate(0 {y})"><title>{escape(s.name)}</title>',
                '<path d="M48 0H1092" stroke="#C7D0CA"/>',
                f'<text x="48" y="37" font-size="23" font-weight="bold">{escape(name)}</text>',
                f'<text x="48" y="64" font-size="16">{MEDIUM[s.medium]} · {TEXTURE[s.texture]} · {DEPTH[s.depth]} · {CONTRAST[s.contrast]}反差</text>',
                f'<text x="48" y="90" font-size="15" font-family="monospace" fill="#52656B">{s.fingerprint[:12]} / {s.treatment}</text>',
            ]
        )
        for x, color in zip((500, 700, 900), s.palette, strict=True):
            out.extend(
                [
                    f'<rect x="{x}" y="16" width="188" height="58" rx="3" fill="{color}" stroke="#192F36" stroke-opacity=".14"/>',
                    f'<text x="{x}" y="96" font-size="16" font-family="monospace">{color}</text>',
                ]
            )
        out.append("</g>")
    out.extend(
        [
            f'<text x="48" y="{height - 24}" font-size="16" fill="#52656B">仅作风格参考，不改变原稿固有色、光源、服装或道具。</text>',
            "</g></svg>",
        ]
    )
    return "\n".join(out) + "\n"
