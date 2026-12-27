"""Portable media references. Validation here is lexical and never touches a filesystem."""

from __future__ import annotations

import re
from typing import Literal, Self
from unicodedata import normalize

from pydantic import ConfigDict, Field, model_validator

from jiang_theatre.asset_pack.contracts import AssetPack, CardId
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Digest, Positive

MediaKind = Literal["image", "audio"]
MEDIA_KINDS: dict[str, MediaKind] = {
    "png": "image",
    "jpg": "image",
    "jpeg": "image",
    "webp": "image",
    "wav": "audio",
}
_DEVICE = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|CLOCK\$|(?:COM|LPT)[0-9¹²³]", re.I)


class MediaEntry(ContractModel):
    model_config = ConfigDict(hide_input_in_errors=True, revalidate_instances="always")

    card_id: CardId
    revision: Positive
    kind: MediaKind
    path: str = Field(strict=True, min_length=1, max_length=1024)
    sha256: Digest
    size: Positive

    @model_validator(mode="after")
    def check_reference(self) -> Self:
        if self.kind == "audio" and not self.card_id.startswith("character."):
            raise ValueError("只有人物身份卡可绑定参考音频")
        validate_media_path(self.path, self.kind)
        return self


def validate_media_path(path: str, kind: MediaKind) -> None:
    # Split before any path normalization: empty, dot and parent segments are invalid.
    parts = path.split("/")
    if (
        len(path) > 1024
        or not path.isprintable()
        or any(c in path for c in '\\:<>"|?*')
        or any(
            not part
            or len(part) > 255
            or part.endswith((" ", "."))
            or _DEVICE.fullmatch(part.partition(".")[0].rstrip(" "))
            for part in parts
        )
    ):
        raise ValueError("媒体路径必须是安全的正斜杠相对路径")
    stem, _, extension = parts[-1].rpartition(".")
    if not stem or MEDIA_KINDS.get(extension.lower()) != kind:
        raise ValueError("媒体扩展名不支持或与类型不符")


class MediaManifest(ContractModel):
    model_config = ConfigDict(hide_input_in_errors=True, revalidate_instances="always")

    kind: Literal["jiang-theatre-production-media"]
    schema_version: Literal["1.0"]
    pack_digest: Digest
    entries: tuple[MediaEntry, ...]

    @model_validator(mode="after")
    def unique_references(self) -> Self:
        count = len(self.entries)
        if len({(e.kind, e.card_id) for e in self.entries}) != count:
            raise ValueError("同一张卡不能重复绑定同类媒体")
        if len({normalize("NFC", e.path.casefold()) for e in self.entries}) != count:
            raise ValueError("媒体路径重复（不区分大小写）")
        if len({(e.kind, e.sha256) for e in self.entries}) != count:
            raise ValueError("同类媒体内容摘要重复")
        return self


def verify_manifest(pack: AssetPack, manifest: MediaManifest) -> None:
    """Check the pack binding, including instances made via unchecked model_copy updates."""
    if MediaManifest.model_validate(manifest) != manifest:
        raise ValueError("媒体清单含未校验的字段或条目")
    if manifest.pack_digest != pack.fingerprint():
        raise ValueError("媒体清单与资产包摘要不符")
    cards = {card.id: card for card in pack.cards}
    for entry in manifest.entries:
        card = cards.get(entry.card_id)
        if card is None:
            raise ValueError("媒体清单引用了未知资产卡")
        if card.revision != entry.revision:
            raise ValueError("媒体引用与资产卡修订号不符")
        if not entry.card_id.startswith(card.kind + ".") or (
            entry.kind == "audio" and card.kind != "character"
        ):
            raise ValueError("媒体引用与资产卡类型不符")
