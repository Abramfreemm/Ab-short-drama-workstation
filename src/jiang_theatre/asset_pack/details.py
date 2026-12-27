"""Literal visual traits in a single action or direction, never inferred from identity."""

from __future__ import annotations

import re
from collections.abc import Iterator

# A line can be revisited for every person and every occurrence of a prop. Reject an
# oversized line rather than cutting off a quote, a negation or a change of subject.
_MAX_LINE = 512
_MAX_VALUE = 100
_TRIM = " \t　（(【[）)】]△▲◆●○□■▽▼◇★☆·"
_STOP = re.compile(r"[。！？!?；;\r\n]|\.(?!\d)")
_COMMA = re.compile(r"[，,、]")
_QUOTES = re.compile(r"“[^“”]*”|‘[^‘’]*’|「[^「」]*」|『[^『』]*』|\"[^\"]*\"|'[^']*'")
_UNPAIRED = re.compile(r"[“”‘’「」『』\"']")
_UNCERTAIN = re.compile(
    r"[：:]|如果|假如|假设|假使|若|要是|倘|一旦|万一|的话|是否|能否|吗|难道|"
    r"假装|假扮|想|梦见|回忆|以为|仿佛|像|似乎|宛如|犹如|可能|也许|或许|应该|希望|"
    r"打算|计划|准备|试图|差点|险些|即将|将要|正要|否认|说|问|喊|告诉|低语|写道"
)


def _sentences(text: str) -> Iterator[tuple[int, str]]:
    if len(text) > _MAX_LINE:
        return
    # Preserve offsets and keep sentence breaks inside speech out of the parser.
    masked = _QUOTES.sub(lambda m: "\0" * len(m[0]), text)
    if _UNPAIRED.search(masked):
        return  # No reliable sentence boundaries inside unclosed speech.
    start = 0
    for stop in _STOP.finditer(masked + "。"):
        sentence = masked[start : stop.start()]
        if stop[0] not in "?？" and not _UNCERTAIN.search(sentence):
            yield start, sentence
        start = stop.end()


_CHARACTER = re.compile(
    r"的?(?:(?:(?:长着|长有|生着|有|是)?(?:一张)?|脸型(?:是|为)?)"
    r"(?P<face>鹅蛋脸|瓜子脸|国字脸|娃娃脸|鸭蛋脸|(?:长方|椭圆|菱|心|圆|方|长)形?脸|"
    r"(?:脸型|脸形|脸庞|面部轮廓)(?:呈|为|是)?(?:方正|圆润|瘦长|棱角分明|鹅蛋形|椭圆形|圆形|方形))"
    r"|(?P<build>(?:身材|身形|身量|体型|体格|体态|身姿|个子)(?:很|较为|略显|略|偏)?"
    r"(?:高挑|高大|修长|纤长|清瘦|瘦削|瘦高|高瘦|瘦小|纤瘦|纤细|单薄|苗条|魁梧|健壮|壮硕|"
    r"壮实|匀称|娇小|矮小|挺拔|健硕|结实|微胖|中等|矮胖|瘦弱|高|矮|瘦|胖)|中等身材|宽肩窄腰)"
    r"|(?P<distinctive>(?:[左右]?(?:眼角|眼尾|眼下|眼|脸颊|脸|面颊|颊|眉尾|眉梢|眉心|耳后|"
    r"嘴角|唇边|鼻尖|下巴|额头|锁骨|手背|手腕|手臂|颈侧)(?:下方|上方|旁|边|处|上|下)?"
    r"(?:长着|长有|生有|有着|有|带着)|有|长着)?(?:[一两]?[颗粒个块枚片对])?"
    r"(?:小|浅褐色|红色|黑色)?(?:泪痣|黑痣|美人痣|朱砂痣|红痣|胎记|酒窝|雀斑|痣)|"
    r"高鼻梁|鼻梁高挺|浓眉大眼|剑眉星目|双眼皮|单眼皮|丹凤眼|杏眼|桃花眼))"
)
# Only these complete asides may intervene without introducing a new subject.
_ASIDE = re.compile(
    r"(?:现年|年仅|今年)?[\d零一二三四五六七八九十百两]{1,5}岁|低声|轻声|微笑|"
    r"(?:身穿|身着|穿着)(?:一[件套袭身])?[黑白灰红蓝]?(?:色)?(?:衬衫|西装|风衣|外套|长裙|制服)"
)


def character_details(text: str, name: str, *, speaker: bool = False) -> dict[str, str]:
    """Carry a literal subject only through adjacent, fully recognised descriptions."""
    details: dict[str, str] = {}
    if not name or len(name) > 40 or not name.strip():
        return details
    for offset, sentence in _sentences(text):
        owns = speaker and offset == 0
        for part in _COMMA.split(sentence):
            body = part.strip(_TRIM)
            if body.startswith(name):
                owns = True
                body = body[len(name) :].strip(_TRIM)
            if not owns or not body or _ASIDE.fullmatch(body):
                continue
            match = _CHARACTER.fullmatch(body)
            if match and match.lastgroup:
                details.setdefault(match.lastgroup, match[match.lastgroup])
            else:
                owns = False
    return details


_COLOR = r"(?:深|浅|米|藏|淡|暗|纯|天|墨|冷|暖)?[黑白灰红蓝绿黄紫粉棕橙青金银褐]色|玫瑰金色|咖啡色"
_MATERIAL = (
    r"(?:金属|不锈钢|铝合金|钛合金|黄铜|青铜|白银|纯银|纯金|玻璃|塑料|陶瓷|实木|红木|大理石|"
    r"皮革|真皮|白玉|翡翠|水晶)(?:制|质)?|[木铁铜钢铝金银纸皮布石玉](?:制|质)"
)
_SHAPE = r"(?:正方|长方|长条|椭圆|半圆|扁圆|圆柱|圆|方|心|菱|三角|六边|水滴|十字|星)形"
_MEASURE = r"(?:\d{1,4}(?:\.\d{1,2})?|[零一二三四五六七八九十百两]{1,5})(?:毫米|厘米|公分|英寸|寸|米|mm|cm)"
_ENGRAVING = (
    r"(?:背面|表面|正面|上)?(?:刻着|刻有|印有|印着|雕有|带有|带着|镶着|镶有)"
    r"(?:一[朵颗枚圈道个])?(?:龙纹|凤纹|云纹|花纹图案|花纹|纹路|梅花|金边|银边|编号|字母|图案|红宝石|蓝宝石|钻石)"
)
_ENGRAVED = re.compile(_ENGRAVING)
_MODIFIER = re.compile(
    rf"(?P<color>{_COLOR})|(?P<material>{_MATERIAL})|(?P<shape>{_SHAPE})|"
    rf"(?P<size>(?:长|宽|高|厚|直径)约?{_MEASURE}|约?{_MEASURE}[长宽高厚]?|"
    r"(?:巴掌|手掌|掌心)大小?|小巧|小号|大号|微型|迷你)|"
    rf"(?P<detail>{_ENGRAVING}|老式|复古|镂空|雕花|磨砂|泛黄)"
)
_PROP_BOUNDARY = re.compile(
    r"(?:拿起|拿着|握着|握住|手持|举起|掏出|取出|接过|捡起|放下|放着|摆着|戴着|攥着|递出)了?|"
    r"(?:手中|手里|桌上)的|以及|[和与及把将]|[这那一两二三][部台只个瓶杯份枚张把支封块条副本串件]"
)
_NEGATIVE = re.compile(r"不(?!锈钢)|未|没|无|并非|而非|勿|别|拒绝")
_PROP_TAIL = re.compile(r"(?:以及|[和与及]|递给|交给|还给|送给|放在|放回|放进|装进|塞进|收进)")


def prop_details(text: str, start: int, end: int) -> dict[str, str]:
    """Parse just the modifier chain abutting this occurrence, never the next clause."""
    if not 0 <= start < end <= len(text) or end - start > 40:
        return {}
    for offset, sentence in _sentences(text):
        left, right = start - offset, end - offset
        if not 0 <= left < right <= len(sentence) or "\0" in sentence[left:right]:
            continue
        prefix = re.split(r"[，,]", sentence[:left])[-1]
        before = prefix.rsplit("、", 1)[-1].strip(_TRIM)
        after = _COMMA.split(sentence[right:], maxsplit=1)[0].strip(_TRIM)
        if _NEGATIVE.search(prefix) or _NEGATIVE.search(after):
            return {}
        details: dict[str, str] = {}
        if after and not _PROP_TAIL.match(after):
            if not _ENGRAVED.fullmatch(after):
                return {}  # e.g. 手机壳, not 手机
            details["detail"] = after
        remaining = _PROP_BOUNDARY.split(before)[-1].strip()
        while remaining:
            match = _MODIFIER.match(remaining)
            if not match or not match.lastgroup or match.lastgroup in details:
                return {}
            details[match.lastgroup] = match[0]
            remaining = remaining[match.end() :].removeprefix("的").lstrip()
        return details
    return {}


_ROOM = (
    r"(?:站台|候车室|候车厅|车站|大厅|大堂|房间|屋子|室内|屋内|客厅|书房|卧室|办公室|会议室|"
    r"餐厅|走廊|病房|舞台|院子|街道|店内|店里|门厅|车厢|教室|厨房|咖啡厅)"
)
_PLACE = (
    rf"(?:(?:{_ROOM}|墙|墙壁|门|大门|窗|窗户|床|沙发|桌|书桌|楼梯|长椅|吧台|入口|出口)的?)?"
    r"(?:左侧|右侧|左边|右边|两侧|两边|正中间|正中央|中间|中央|尽头|前方|后方|角落|一角|门口|"
    r"入口|出口|四周|左前方|右前方|上方|下方|旁边|对面|上|下|前|后|边|旁|外|里|内|中)|"
    rf"{_ROOM}|墙角|窗边|门边|墙上|远处|近处|靠墙|靠窗"
)
_FIXTURE = (
    r"(?:[一二三四五六七八九十两几数\d]{1,3}[座排张把只幅台组面盏个条根架对扇套列片堵块件圈])?"
    rf"(?:(?:{_COLOR}|{_MATERIAL}|{_SHAPE}|木|铁|石|藤编|布艺|铁艺|老式|旧式|陈旧|破旧|古旧|"
    r"中式|欧式|复古|宽大|低矮|高大|厚重|巨大|崭新|旧)的?){0,3}"
    r"(?:长椅|长凳|座椅|候车椅|站钟|挂钟|壁钟|座钟|落地钟|时钟|钟|沙发|茶几|书架|书柜|椅子|"
    r"桌子|会议桌|办公桌|长桌|餐桌|书桌|圆桌|桌椅|桌|椅|床|吧台|钢琴|衣柜|吊灯|落地灯|壁灯|"
    r"镜子|挂画|窗帘|窗户|地毯|楼梯|灯柱|电视柜|屏风|储物柜|石柱|栏杆|广告牌|路灯|指示牌|落地窗)"
)
_SETTING = re.compile(
    rf"在?(?:{_PLACE})(?:有|是|摆着|放着|摆放着|置有|立着|竖着|挂着|悬着|设有|陈列着|"
    rf"安放着|铺着|矗立着|装有)(?P<forward>{_FIXTURE})|"
    rf"(?P<reverse>{_FIXTURE})(?:摆|放|摆放|立|挂|悬挂|安放|铺)在(?:{_PLACE})|"
    rf"(?:{_ROOM}的?)?(?:地面|地板|墙面|墙壁|天花板)(?:是|铺着|铺满|铺有|覆着)(?:{_COLOR})?"
    rf"(?:{_MATERIAL}|青石|瓷砖|地砖|木地板)(?:地砖|砖|板)?|"
    rf"{_ROOM}(?:宽敞|开阔|空旷|狭长|狭窄|狭小|方正)"
)


def scene_details(text: str) -> dict[str, str]:
    """Keep one contiguous run of explicit static placements with its first fixture."""
    for _, sentence in _sentences(text):
        sentence = sentence.strip(_TRIM)
        details: dict[str, str] = {}
        start = 0
        for part in re.finditer(r"[^，,]+", sentence):
            setting = _SETTING.fullmatch(part[0].strip())
            if not setting:
                if details:
                    break
                continue
            if not details:
                start = part.start()
            layout = sentence[start : part.end()].strip()
            if len(layout) > _MAX_VALUE:
                break
            details["layout"] = layout
            if fixture := setting["forward"] or setting["reverse"]:
                details.setdefault("furniture", fixture)
        if details:
            return details
    return {}
