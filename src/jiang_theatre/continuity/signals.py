"""Local, literal evidence in an action or a speaker's stage direction."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Literal

_SENTENCE = re.compile(r"[。.!！?？；;\r\n]")
_COMMA = re.compile(r"[，,]")
_TRIM = " \t　（(【[）)】]△▲◆●○□■▽▼◇★☆·"
_HYPOTHESIS = re.compile(
    r"如果|假如|假设|假使|要是|若是|(?:^|[（(，,])若|倘|一旦|万一|想象|假想|梦见|的话|是否|假装|假扮|假若|假定|能否|吗"
)
_UNCERTAIN = re.compile(
    r"未|没|不|无意|并非|否认|否定|别|勿|并无|计划|准备|想|打算|试图|试着|决定|企图|"
    r"即将|将要|正要|差点|险些|可能|也许|似乎|仿佛|好像|希望|应该|会不会|能否|吗|么"
)
_ADVERB = re.compile(
    r"^(?:随后|接着|然后|又|再|并|便|却|则|突然|轻轻|缓缓|慢慢|猛地|随手|用力|已经|已){1,2}"
)
_ASIDE = re.compile(r"(?:低声|小声|轻声|冷笑|微笑|抬头|低头|转身|起身|回头|点头|摇头|走来|走进来)")


def _name(value: str, names: tuple[str, ...]) -> str | None:
    return max((n for n in names if n and value.startswith(n)), key=len, default=None)


def _subject(value: str, names: tuple[str, ...], implicit: str | None) -> tuple[str | None, str]:
    value = value.strip(_TRIM)
    actor = _name(value, names)
    if actor:
        value = value[len(actor) :].lstrip(_TRIM)
    return actor or implicit, _ADVERB.sub("", value, count=1).strip()


_AGE = re.compile(
    r"(?:今年|现年|年仅|年满|刚满|年龄[为：:]?)?\s{0,3}"
    r"([0-9]{1,3}|[零一二三四五六七八九十百两]{1,5})\s{0,3}岁"
)
_LOOK = re.compile(
    r"(?:身穿|身着|穿着|穿上|换上|换成|身披|披着|穿|着|换)(?:了)?(?:一[件套身袭条])?"
    r"((?:浅|深|米|藏|淡|暗|大|纯)?[黑白灰红蓝绿黄紫粉棕橙青金银咖]?(?:色)?(?:的)?"
    r"(?:格子|条纹|碎花|牛仔|丝质|真丝|皮质|长袖|短袖|修身)?"
    r"(?:衬衫|衬衣|西装|西服|外套|风衣|大衣|夹克|皮衣|毛衣|卫衣|T恤|连衣裙|长裙|短裙|裙子|"
    r"礼服|婚纱|旗袍|制服|校服|病号服|白大褂|睡衣|便装|运动服|长袍|长衫|裤子|长裤|短裤))"
)
_MAKEUP = re.compile(r"(?:化着|化了|化上|化|画着|画了|上了)(淡妆|浓妆|裸妆|烟熏妆|舞台妆)")
_HAIR = re.compile(
    r"(?:扎起|扎着|扎了|梳起|梳着|梳了|梳成|绑起|绑着)(?:了)?(?:一[个条])?(高马尾|低马尾|双马尾|马尾辫|马尾|丸子头|麻花辫)"
)
_INJURY = re.compile(
    r"的?((?:[左右]?(?:手腕|手臂|手指|手背|手掌|胳膊|肩膀|小腿|大腿|膝盖|脚踝|手|臂|肩|腿|脚|眼|脸)"
    r"|额头|头部|胸口|腹部|背部|脸上|身上)?)(?:已经|已)?"
    r"(受了?伤|负伤|受重伤|骨折|流血|出血|擦伤|划伤|烧伤|中枪|中刀)"
)
_RECOVERED = re.compile(
    r"的?(?:[左右]?(?:手臂|手腕|手|臂|脚|腿|肩))?的?"
    r"(?:(?:伤口|伤势|伤)(?:已经|已|完全|彻底){0,2}(?:好|恢复)|"
    r"(?:伤口|伤势|伤)?(?:已经|已|完全|彻底){0,2}(?:痊愈|康复|愈合|伤愈|恢复健康))"
)
_MOTION = re.compile(
    r"(?:走进|走出|走向|走来|站在|坐在|出现在|推门|看向|望向)[\u3400-\u9fff]{0,12}"
)


def character_signals(
    text: str, names: tuple[str, ...], speaker: str | None = None
) -> Iterator[tuple[str, Literal["age", "look", "makeup", "hair", "injury"], str]]:
    """Carry a subject only through adjacent, recognised descriptions, never across sentences."""
    start = 0
    for stop in _SENTENCE.finditer(text + "。"):
        sentence = text[start : stop.start()]
        start = stop.end()
        if stop[0] in "?？" or _HYPOTHESIS.search(sentence):
            continue
        actor = speaker if speaker in names else None
        for part in _COMMA.split(sentence):
            actor, body = _subject(part, names, actor)
            if not actor or not body or _ASIDE.fullmatch(body):
                continue
            if _UNCERTAIN.search(body):
                actor = None
                continue
            age = _AGE.match(body)
            if age:
                body = body[age.end() :].lstrip(_TRIM)
            if look := _LOOK.match(body):
                tail = body[look.end() :]
                if not tail or _MOTION.fullmatch(tail):
                    if age:
                        yield actor, "age", age[1] + "岁"
                    yield actor, "look", look[1]
                    if tail:
                        actor = None
                    continue
            if age and not body:
                yield actor, "age", age[1] + "岁"
            elif not age and (makeup := _MAKEUP.fullmatch(body)):
                yield actor, "makeup", makeup[1]
            elif not age and (hair := _HAIR.fullmatch(body)):
                yield actor, "hair", hair[1]
            elif not age and (injury := _INJURY.fullmatch(body.removesuffix("了"))):
                yield actor, "injury", injury[1] + injury[2].replace("受了伤", "受伤")
            elif not age and _RECOVERED.fullmatch(body.removesuffix("了")):
                yield actor, "injury", "痊愈"
            else:
                actor = None


_TAKE = re.compile(
    r"(?:手里|手中|从包里|从口袋里|从桌上)?"
    r"(?:拿起|拿着|拿到|拿走|接过|接住|收下|握住|握着|紧握|攥着|捡起|举起|手持|持有|掏出|取出)了?"
)
_TRANSFER = re.compile(r"(?:递给|交给|传给|送给|还给|转交给|归还给|塞给)了?")
_DETERMINER = re.compile(
    r"(?:手里|手中|桌上|自己)?的?(?:这|那|另|另外|第)?[一二三两]?[部台只个瓶杯份枚张把支封]?"
    r"(?:[黑白红蓝金银灰]色?的?|新的|旧的)?"
)
_EFFECTS = (
    (
        "damaged",
        re.compile(r"(?:摔碎|摔坏|打碎|砸碎|砸坏|撕毁|撕碎|撕破|折断|弄坏|毁坏|损坏|破损|碎裂)了?"),
    ),
    ("consumed", re.compile(r"(?:喝光|喝完|吃光|吃完|用光|用完|耗尽|消耗完|烧光|烧尽)了?")),
    ("restored", re.compile(r"(?:修好|修复|修理好|修补好|恢复原状)了?")),
)


def _fronted(verb: str) -> bool:
    return not verb or (verb.startswith(("把", "将")) and bool(_DETERMINER.fullmatch(verb[1:])))


def prop_signals(
    text: str, start: int, end: int, names: tuple[str, ...], speaker: str | None = None
) -> Iterator[tuple[Literal["holder", "condition"], str, str | None]]:
    """Match both sides of just this occurrence, without rewriting its source offsets."""
    if not 0 <= start < end <= len(text) or end - start > 80:
        return
    # The caller invokes us once per mention. Do not rescan an entire long line each time.
    left = text[max(0, start - 256) : start]
    right = text[end : end + 256]
    previous = _SENTENCE.split(left)
    stop = _SENTENCE.search(right)
    if (len(previous) == 1 and start > 256) or (not stop and end + 256 < len(text)):
        return
    if stop:
        if stop[0] in "?？":
            return
        right = right[: stop.start()]
    left = previous[-1]
    if _HYPOTHESIS.search(left) or _HYPOTHESIS.search(right):
        return
    *prior, before = _COMMA.split(left)
    after = _COMMA.split(right, maxsplit=1)[0].strip(_TRIM)
    actor = speaker if speaker in names else None
    for clause in prior:
        actor, body = _subject(clause, names, actor)
        if body and not (_ASIDE.fullmatch(body) or _LOOK.fullmatch(body)):
            actor = None
    actor, verb = _subject(before, names, actor)
    if _UNCERTAIN.search(verb) or _UNCERTAIN.search(after):
        return
    if handoff := _TRANSFER.match(after):
        recipient = after[handoff.end() :].strip()
        if recipient in names and recipient and _fronted(verb):
            yield "holder", recipient, actor
        return
    if not after and actor:
        if (take := _TAKE.match(verb)) and _DETERMINER.fullmatch(verb[take.end() :]):
            yield "holder", actor, None
            return
        if verb.startswith("从") and (sender := _name(verb[1:], names)):
            if re.fullmatch(r"(?:手中|手里|那里)(?:接过|拿过|取回)了?", verb[1 + len(sender) :]):
                yield "holder", actor, sender
            return
    if _fronted(verb):
        if after.startswith("被"):
            after = after[1:]
            if agent := _name(after, names):
                after = after[len(agent) :]
        verb = _ADVERB.sub("", after, count=1)
    elif after:
        return
    for condition, pattern in _EFFECTS:
        if (effect := pattern.match(verb)) and _DETERMINER.fullmatch(verb[effect.end() :]):
            yield "condition", condition, None
            return
