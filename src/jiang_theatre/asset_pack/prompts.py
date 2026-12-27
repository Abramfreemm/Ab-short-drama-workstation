"""Render reference-image prompts from reviewed facts, without inferring missing features."""

from __future__ import annotations

from collections.abc import Mapping

__all__ = ["render_prompts"]

_STYLES = {
    "都市电影感": (
        "urban cinematic lighting, subtle color grading",
        "采用都市电影感，光影自然，色调克制。",
    ),
    "hk_retro": (
        "retro Hong Kong cinema, fine film grain",
        "采用复古港片风格，保留细腻的胶片颗粒。",
    ),
    "guofeng_dark": ("dark guofeng, layered ink wash", "采用暗调国风，以水墨浓淡拉开层次。"),
    "cel_comic": (
        "cel-shaded comic art, crisp linework",
        "采用赛璐璐漫画风格，以清晰的线条和色块塑形。",
    ),
}
_MISSING = {
    "-",
    "—",
    "?",
    "？",
    "n/a",
    "none",
    "null",
    "unknown",
    "unspecified",
    "tbd",
    "不明",
    "不详",
    "未知",
    "待定",
    "未明",
    "未详",
    "未说明",
    "未明确",
    "未提及",
    "未指定",
    "未标注",
    "未标注场景",
    "未提供",
    "未标明",
    "不确定",
    "年龄不详",
    "年龄未知",
}

# Translate whole values only. Substring replacements can change a name, a side or a negation.
_TERMS = {
    "鹅蛋脸": "oval face",
    "圆脸": "round face",
    "方脸": "square face",
    "身材高挑": "tall build",
    "身材瘦削": "lean build",
    "白衬衫": "white shirt",
    "白色衬衫": "white shirt",
    "黑色风衣": "black trench coat",
    "黑色西装": "black suit",
    "淡妆": "light makeup",
    "浓妆": "heavy makeup",
    "裸妆": "natural makeup",
    "烟熏妆": "smoky eye makeup",
    "舞台妆": "stage makeup",
    "高马尾": "high ponytail",
    "低马尾": "low ponytail",
    "马尾": "ponytail",
    "双马尾": "twin ponytails",
    "短发": "short hair",
    "长发": "long hair",
    "左手受伤": "injured left hand",
    "右手受伤": "injured right hand",
    "痊愈": "fully healed",
    "金属": "metal",
    "木质": "wood",
    "玻璃": "glass",
    "塑料": "plastic",
    "黑色": "black",
    "白色": "white",
    "红色": "red",
    "蓝色": "blue",
    "金色": "gold-colored",
    "银色": "silver-colored",
    "圆形": "round",
    "方形": "square",
    "长方形": "rectangular",
    "椭圆形": "oval",
}
_PROPS = {
    "手机": "mobile phone",
    "智能手机": "smartphone",
    "电脑": "computer",
    "笔记本电脑": "laptop",
    "手表": "wristwatch",
    "怀表": "pocket watch",
    "戒指": "ring",
    "钻戒": "diamond ring",
    "项链": "necklace",
    "玉佩": "jade pendant",
    "钥匙": "key",
    "车钥匙": "car key",
    "钥匙串": "bunch of keys",
    "眼镜": "eyeglasses",
    "信封": "envelope",
    "照片": "photograph",
    "钱包": "wallet",
    "行李箱": "suitcase",
    "护照": "passport",
    "雨伞": "umbrella",
    "离婚协议": "divorce agreement",
    "DNA报告": "DNA report",
}
_TIME = {
    "晨": ("morning", "清晨"),
    "日": ("daytime", "白天"),
    "黄昏": ("dusk", "黄昏"),
    "夜": ("night", "夜晚"),
}
_WEATHER = {
    "晴": ("clear weather", "天气晴朗"),
    "雨": ("rain", "正在下雨"),
    "雪": ("snow", "正在下雪"),
    "雨夹雪": ("sleet", "正下着雨夹雪"),
    "阴": ("overcast", "天色阴沉"),
    "风": ("windy", "正在刮风"),
    "雾": ("fog", "有雾"),
}


def _person(kind: str, name: str, facts: Mapping[str, str]) -> tuple[list[str], str, str]:
    tags = [f"character reference for {name}", "same person", "consistent identity"]
    if kind == "character":
        tags.extend(
            (
                "full-body three-view turnaround",
                "front view",
                "side view",
                "back view",
                "equal scale",
            )
        )
        text = (
            f"为{name}绘制全身三视图，按正面、侧面、背面的顺序等比例并排。"
            "三个视角下人物身份一致，五官和身形保持不变。"
        )
        avoid = "inconsistent identity, mismatched proportions, missing views"
    else:
        tags.extend(("full-body wardrobe reference", "head to toe", "matching facial features"))
        text = (
            f"为{name}绘制全身妆造图，沿用人物参考图的五官和体型，保持身份一致。"
            "人物从头到脚完整入画，清楚展现服装轮廓。"
        )
        avoid = "inconsistent identity, different face, cropped feet, cropped head"

    details: list[str] = []
    if age := facts.get("age"):
        number = age.removesuffix("岁").strip()
        tags.append(f"{number} years old" if number.isdecimal() else f"age {age}")
        details.append(f"年龄为{age}岁" if age.isdecimal() else f"年龄为{age}")
    for key, prefix in (
        ("face", "面部特征为"),
        ("build", ""),
        ("distinctive", ""),
        ("look", "身穿"),
        ("makeup", "妆容为"),
        ("hair", "发型为"),
        ("injury", ""),
    ):
        if value := facts.get(key):
            tags.append(_TERMS.get(value, value))
            details.append(prefix + value)
    if details:
        text += "，".join(details) + "。"
    return tags, text + "称谓仅供识别，不在画面中标注姓名。", avoid


def _scene(name: str, facts: Mapping[str, str]) -> tuple[list[str], str, str]:
    tags = ["environment design", "wide shot", "no people", "coherent perspective", name]
    if (place := facts.get("location")) and place != name:
        tags.append(place)
        name = f"{place}的{name}"
    interior = facts.get("interior", "")
    if interior:
        tags.append({"内景": "interior", "外景": "exterior"}.get(interior, interior))
    text = f"用无人物的广角空镜展现{name}{interior}，以统一的透视交代空间层次。"
    atmosphere: list[str] = []
    if period := facts.get("time"):
        tag, phrase = _TIME.get(period, (period, period))
        tags.append(tag)
        atmosphere.append(f"时值{phrase}")
    if weather := facts.get("weather"):
        tag, phrase = _WEATHER.get(weather, (weather, f"天气为{weather}"))
        tags.append(tag)
        atmosphere.append(phrase)
    if atmosphere:
        text += "，".join(atmosphere) + "。"
    layout = facts.get("layout", "")
    if layout:
        tags.append(f"layout: {layout}")
        text += layout + "。"
    if (furniture := facts.get("furniture")) and furniture not in layout:
        tags.append(f"furniture: {furniture}")
        text += f"画面中可见{furniture}。"
    return tags, text, "people, silhouettes, human reflections, distorted perspective"


def _prop(name: str, facts: Mapping[str, str]) -> tuple[list[str], str, str]:
    tags = [
        f"single prop reference: {_PROPS.get(name, name)}",
        "isolated on white background",
        "no hands",
        "clear silhouette",
    ]
    text = f"在纯白底上单独展示{name}，保留清晰的轮廓。画面中不出现手或其他物件。"
    details: list[str] = []
    for key, prefix in (
        ("material", "材质为"),
        ("color", "颜色为"),
        ("shape", "外形为"),
        ("size", ""),
    ):
        if value := facts.get(key):
            tags.append(_TERMS.get(value, value))
            details.append(prefix + value)
    if details:
        text += "，".join(details) + "。"
    if detail := facts.get("detail"):
        tags.append(f"detail: {detail}")
        text += f"清晰呈现{detail}的细节。"
    condition = facts.get("condition", "")
    state = {"damaged": "这件道具已经损坏。", "restored": "这件道具已修复。"}.get(condition)
    if state:
        tags.append(condition)
        text += state
    return tags, text, "hands, people, cluttered background, duplicate objects"


def render_prompts(
    kind: str,
    name: str,
    traits: Mapping[str, str],
    *,
    style: str,
    additions: tuple[str, ...] = (),
) -> tuple[str, str, str]:
    """Return tag, Chinese prose and negative prompts; preserve manual additions in order."""
    name, style = name.strip(), style.strip()
    if not name or not style:
        raise ValueError("名称和风格不能为空")
    facts = {
        key: value
        for key, raw in traits.items()
        if (value := raw.strip()) and value.casefold() not in _MISSING
    }
    if kind in ("character", "look"):
        tags, text, avoid = _person(kind, name, facts)
    elif kind == "scene":
        tags, text, avoid = _scene(name, facts)
    elif kind == "prop":
        tags, text, avoid = _prop(name, facts)
    else:
        raise ValueError(f"不支持的资产类型：{kind}")

    style_key = "都市电影感" if style == "urban_cine" else style
    art, direction = _STYLES.get(style_key, (f"style: {style}", f"整体风格采用{style}。"))
    tags.append(art)
    text += direction
    for addition in additions:
        if extra := addition.strip():
            tags.append(extra)
            text += extra if extra.endswith(("。", "！", "？")) else extra + "。"
    tags.append("no text")
    text += "画面中不出现文字或水印。"
    return (
        ", ".join(tags),
        text,
        f"text, watermark, name labels, captions, logo, signature, {avoid}",
    )
