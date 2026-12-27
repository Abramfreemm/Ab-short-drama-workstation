"""Read the input subset of browser backups, never their gateway or result objects."""

from __future__ import annotations

from typing import Any

from jiang_theatre.models import EngineOptions
from jiang_theatre.storage.models import Project, ProjectLibrary

_PACES = {"fast": "vertical", "normal": "standard", "slow": "horizontal"}
_OPTION_NAMES = {
    "aspect": "aspect",
    "shotDur": "segment_seconds",
    "epTarget": "episode_target_seconds",
    "paceMode": "pace_mode",
}


def _convert(raw: dict[str, Any]) -> Project:
    if "script" not in raw:
        raise ValueError("旧版项目缺少剧本字段")
    opts = raw.get("opts", {})
    if not isinstance(opts, dict):
        raise ValueError("旧版项目参数必须是对象")
    mapped = {new: opts[old] for old, new in _OPTION_NAMES.items() if old in opts}
    pace = mapped.get("pace_mode")
    if isinstance(pace, str):
        mapped["pace_mode"] = _PACES.get(pace, pace)
    if "styleId" in raw:
        # Keep the identifier, not a translated label that may change later.
        mapped["style"] = raw["styleId"]
    title = raw.get("title", "")
    return Project.new(
        title="未命名项目" if isinstance(title, str) and not title.strip() else title,
        script=raw["script"],
        notes=raw.get("notes", ""),
        pinned=raw.get("pinned", False),
        options=EngineOptions.model_validate(mapped, strict=True),
    )


def migrate_browser_backup(data: dict[str, Any]) -> ProjectLibrary:
    """Only recognize the two versioned envelopes produced by the original UI."""
    raw_projects: object
    if data.get("kind") == "ai-drama-project" and type(data.get("v")) is int and data["v"] == 2:
        raw_projects = [data.get("project")]
        active = None
    elif (
        data.get("__type") == "aidrama-studio"
        and type(data.get("version")) is int
        and data["version"] == 1
        and "kind" not in data
    ):
        raw_projects = data.get("projects")
        active = data.get("activeId")
    else:
        raise ValueError("不支持的项目备份类型或版本")
    if not isinstance(raw_projects, list) or not raw_projects:
        raise ValueError("旧版备份没有项目列表")
    projects: list[Project] = []
    ids: dict[str, str] = {}
    for raw in raw_projects:
        if not isinstance(raw, dict):
            raise ValueError("旧版项目必须是对象")
        project = _convert(raw)
        old_id = raw.get("id")
        if old_id is not None:
            if not isinstance(old_id, str) or not old_id or old_id in ids:
                raise ValueError("旧版项目 ID 无效或重复")
            ids[old_id] = project.id
        projects.append(project)
    selected = ids.get(active) if isinstance(active, str) else None
    return ProjectLibrary.of(tuple(projects), selected or projects[0].id)
