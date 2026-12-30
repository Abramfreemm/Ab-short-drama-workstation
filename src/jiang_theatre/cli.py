"""Command-line adapter. Domain modules remain unaware of argv and filesystem policy."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ValidationError

from jiang_theatre.acting import ActingOptions, ActingPlan
from jiang_theatre.acting_cli import add_acting_commands
from jiang_theatre.agent_bridge import add_agent_bridge_commands
from jiang_theatre.asset_pack import (
    AssetPack,
    EditSheet,
    PackDiff,
    build_asset_pack,
    compare_packs,
    pack_markdown,
)
from jiang_theatre.assets import AssetIndex, extract_assets
from jiang_theatre.beats import BeatPlan, analyze_beats, beat_totals, beats_markdown
from jiang_theatre.beats.signals import LABELS
from jiang_theatre.blocking import BlockingOptions, BlockingPlan
from jiang_theatre.blocking_cli import add_blocking_commands
from jiang_theatre.camera import CameraPlan
from jiang_theatre.camera_cli import add_camera_commands
from jiang_theatre.continuity import ContinuityReport, ReviewSheet, analyze_continuity
from jiang_theatre.director import DirectorBook, DirectorSheet, Revision
from jiang_theatre.director_cli import add_director_commands
from jiang_theatre.grading import GradeOptions, GradePlan
from jiang_theatre.grading_cli import add_grade_commands
from jiang_theatre.illumination import LightingPlan, LightOptions
from jiang_theatre.illumination_cli import add_lighting_commands
from jiang_theatre.importers import ENCODINGS, FORMATS, read_document
from jiang_theatre.local_api import add_api_commands
from jiang_theatre.mcp_server import add_mcp_commands
from jiang_theatre.models import (
    EngineOptions,
    ExportEnvelope,
    ParseResult,
    PipelineResult,
    Storyboard,
)
from jiang_theatre.pipeline import generate
from jiang_theatre.production import MediaManifest, ProductionOptions, ProductionPlan
from jiang_theatre.production_cli import add_production_commands
from jiang_theatre.provenance import ScriptDocument, SourceMap
from jiang_theatre.security import (
    InputSecurityError,
    read_json_object,
    read_result,
    result_envelope,
    safe_output_path,
    write_contract_atomic,
    write_json_atomic,
    write_text_atomic,
)
from jiang_theatre.soundscape import SoundOptions, SoundPlan
from jiang_theatre.soundscape_cli import add_sound_commands
from jiang_theatre.storage import ProjectLibrary, ProjectStore
from jiang_theatre.storyboard import generate_storyboard
from jiang_theatre.timing import TimingPlan
from jiang_theatre.timing_cli import add_timing_commands
from jiang_theatre.visual import StyleOptions, StylePlan, StyleProfile
from jiang_theatre.visual_cli import add_style_commands
from jiang_theatre.workbench import ChangePreview, CommitReceipt, ShotView
from jiang_theatre.workbench_cli import add_workbench_commands
from jiang_theatre.workspace_cli import add_workspace_commands


def _option_changes(args: argparse.Namespace) -> dict[str, object]:
    return {
        name: value
        for name, value in vars(args).items()
        if name in EngineOptions.model_fields and value is not None
    }


def _options(args: argparse.Namespace) -> EngineOptions:
    return EngineOptions.model_validate(_option_changes(args))


def _add_engine_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--aspect", choices=["9:16", "16:9", "4:3", "1:1"])
    parser.add_argument("--pace-mode", choices=["auto", "vertical", "standard", "horizontal"])
    parser.add_argument("--segment-seconds", type=float)
    parser.add_argument("--episode-target-seconds", type=float)
    parser.add_argument("--seed")
    parser.add_argument("--style")
    parser.add_argument("--max-dialogue-chars", type=int)


def _document(path: str | Path, args: argparse.Namespace) -> ScriptDocument:
    doc = read_document(path, encoding=args.encoding)
    for warning in doc.source_map.warnings:
        print(f"提示：{warning}", file=sys.stderr)
    return doc


def _ingest(args: argparse.Namespace) -> int:
    doc = _document(args.input, args)
    output = write_contract_atomic(args.output, doc)
    print(f"已导入 {doc.source_map.format} | {len(doc.source_map.origins)} 行 | {output}")
    return 0


def _trace(args: argparse.Namespace) -> int:
    envelope = read_result(args.input)
    if args.source is not None:
        original = _document(args.source, args)
        if (
            original.mapping != envelope.source_map
            or original.source_map.source_sha256 != envelope.result.parse.source_sha256
        ):
            raise InputSecurityError("原文件内容或来源坐标与分镜结果不一致")
    rows = (
        envelope.trace_shot(args.shot)
        if args.shot is not None
        else ((args.line, envelope.locate(args.line)),)
    )
    fmt = envelope.source_map.format if envelope.source_map else "normalized-text"
    for number, origin in rows:
        location = origin.model_dump(exclude_none=True)
        print(json.dumps({"source_line": number, "format": fmt, **location}, ensure_ascii=False))
    return 0


def _build(args: argparse.Namespace) -> int:
    if Path(args.output).resolve() == Path(args.input).resolve():
        raise InputSecurityError("不能将分镜结果覆盖到剧本原件上")
    doc = _document(args.input, args)
    result = generate(doc.text, _options(args), source_map=doc.mapping)
    output = write_json_atomic(
        args.output, result_envelope(result, doc.mapping), overwrite=args.overwrite
    )
    print(
        f"已生成 {output} | {len(result.parse.scenes)} 场 | "
        f"{len(result.storyboard.segments)} 段 | {result.storyboard.total_shots} 镜"
    )
    return 0


def _batch(args: argparse.Namespace) -> int:
    source_root = Path(args.input_dir).resolve()
    if not source_root.is_dir():
        raise InputSecurityError("批量输入必须是目录")
    pattern = "*" if args.all_formats else args.pattern
    if (
        not pattern
        or Path(pattern).is_absolute()
        or Path(pattern).drive
        or ".." in Path(pattern).parts
    ):
        raise InputSecurityError("批量匹配模式必须位于输入目录内")
    output_root = Path(args.output_dir).resolve()
    if output_root == source_root:
        raise InputSecurityError("批量输出必须位于独立目录")
    files = sorted(
        path
        for path in source_root.rglob(pattern)
        if path.is_file()
        and not (output_root.is_relative_to(source_root) and path.is_relative_to(output_root))
        and (not args.all_formats or path.suffix.lower()[1:] in FORMATS)
    )
    if not files:
        raise InputSecurityError("批量目录中没有匹配文件")
    succeeded = 0
    failed = 0
    for source in files:
        try:
            relative = source.relative_to(source_root)
            output = safe_output_path(
                args.output_dir, relative.with_suffix(relative.suffix + ".json")
            )
            if not source.resolve().is_relative_to(source_root):
                raise InputSecurityError("批量输入超出指定目录")
            doc = _document(source, args)
            result = generate(doc.text, _options(args), source_map=doc.mapping)
            write_json_atomic(
                output, result_envelope(result, doc.mapping), overwrite=args.overwrite
            )
            succeeded += 1
        except (InputSecurityError, ValidationError, OSError, ValueError) as exc:
            failed += 1
            print(f"跳过 {source.name}：{type(exc).__name__}", file=sys.stderr)
    print(f"批量完成：成功 {succeeded}，失败 {failed}")
    return 1 if failed else 0


def _script_input(args: argparse.Namespace) -> tuple[str, SourceMap | None, EngineOptions | None]:
    options = None
    if args.library is not None:
        project = ProjectStore(args.library).read().get(args.id)
        text, mapping, options = project.script, project.source_map, project.options
    else:
        if args.id is not None:
            raise ValueError("--id 只能与 --library 一起使用")
        doc = _document(args.input, args)
        text, mapping = doc.text, doc.mapping
    if not text.strip():
        raise ValueError("剧本为空，无法分析")
    return text, mapping, options


def _beats(args: argparse.Namespace) -> int:
    text, mapping, project_options = _script_input(args)
    envelope = read_result(args.reconcile) if args.reconcile else None
    pack = AssetPack.model_validate(read_json_object(args.pack)) if args.pack else None
    plan = analyze_beats(
        text, source_map=mapping, options=project_options, result=envelope, pack=pack
    )
    if args.strict:
        if envelope is None:
            raise ValueError("严格模式需要 --reconcile 指定原分镜结果")
        if generate_storyboard(envelope.result.parse, plan.options) != envelope.result.storyboard:
            raise ValueError("现有分镜与同参数重建结果不一致")
    output = write_contract_atomic(args.output, plan)
    print(
        f"已生成 {output} | {len(plan.units)} 个叙事单元 | "
        + (
            "、".join(f"{LABELS[name]} {count}" for name, count in beat_totals(plan))
            or "未识别到明确节拍"
        )
        + (f" | {len(plan.shots)} 镜已逐条核对" if plan.shots else "")
    )
    return 0


def _beat_check(args: argparse.Namespace) -> int:
    plan = BeatPlan.model_validate(read_json_object(args.input))
    if args.source or args.result or args.pack:
        if bool(args.result) != bool(plan.storyboard_digest) or bool(args.pack) != bool(
            plan.pack_digest
        ):
            raise ValueError("复算必须提供计划关联的分镜和资产包，不能增减引用")
        envelope = read_result(args.result) if args.result else None
        pack = AssetPack.model_validate(read_json_object(args.pack)) if args.pack else None
        doc = _document(args.source, args) if args.source else None
        if doc:
            replay = analyze_beats(
                doc.text, source_map=doc.mapping, options=plan.options, result=envelope, pack=pack
            )
        elif envelope:
            replay = analyze_beats(
                envelope.result.parse,
                source_map=envelope.source_map,
                options=plan.options,
                result=envelope,
                pack=pack,
            )
        else:
            raise ValueError("复算需要原剧本或分镜")
        if replay != plan:
            raise ValueError("节拍计划与复算结果不一致，请核对来源和关联版本")
        print("节拍复算一致")
    else:
        print("节拍计划结构有效（未核对外部原件）")
    return 0


def _beat_markdown(args: argparse.Namespace) -> int:
    plan = BeatPlan.model_validate(read_json_object(args.input))
    output = write_text_atomic(args.output, beats_markdown(plan))
    print(f"已导出叙事单元报告：{output} | {len(plan.units)} 单元")
    return 0


def _pack(args: argparse.Namespace) -> int:
    if args.action == "build":
        text, mapping, project_options = _script_input(args)
        review = ReviewSheet.model_validate(read_json_object(args.review)) if args.review else None
        previous = (
            AssetPack.model_validate(read_json_object(args.previous)) if args.previous else None
        )
        edits = EditSheet.model_validate(read_json_object(args.edits)) if args.edits else None
        defaults = project_options or (previous.options if previous else EngineOptions())
        settings = EngineOptions.model_validate({**defaults.model_dump(), **_option_changes(args)})
        pack = build_asset_pack(
            text,
            source_map=mapping,
            review=review,
            continuity=ContinuityReport.model_validate(read_json_object(args.continuity))
            if args.continuity
            else None,
            options=settings,
            previous=previous,
            edits=edits,
            strict=args.strict,
        )
        output = write_contract_atomic(args.output, pack)
        print(
            f"已生成 {output} | 第 {pack.version} 版 | {len(pack.cards)} 张卡 | {len(pack.shots)} 镜 | {len(pack.pending)} 项待审 | {len(pack.conflicts)} 项连续性警告 | {len(pack.warnings)} 条说明"
        )
        return 0
    pack = AssetPack.model_validate(read_json_object(args.pack))
    if args.action == "template":
        print(f"已导出修订表：{write_contract_atomic(args.output, pack.template())}")
    elif args.action == "export":
        print(f"已导出 Markdown：{write_text_atomic(args.output, pack_markdown(pack))}")
    elif args.action == "diff":
        other = AssetPack.model_validate(read_json_object(args.other))
        diff = compare_packs(pack, other)
        output = write_contract_atomic(args.output, diff)
        print(
            f"已对照 {output} | {len(diff.changed)} 张卡变化 | {len(diff.changed_shots)} 镜引用变化"
        )
    elif args.action == "check":
        if args.result:
            pack.verify_result(read_result(args.result))
        print(
            f"资产包契约有效 | 第 {pack.version} 版 | {len(pack.cards)} 张卡 | {len(pack.shots)} 镜"
        )
    return 0


def _continuity(args: argparse.Namespace) -> int:
    text, mapping, _ = _script_input(args)
    review = ReviewSheet.model_validate(read_json_object(args.review)) if args.review else None
    report = analyze_continuity(text, source_map=mapping, review=review)
    if args.template:
        output = write_contract_atomic(args.output, report.template())
        print(f"已生成确认表 {output} | {len(report.pending)} 项待核对；pending 不会合并")
    else:
        output = write_contract_atomic(args.output, report)
        people = sum(i.category == "character" for i in report.identities)
        print(
            f"已生成 {output} | 人物组 {people} | 道具组 {len(report.identities) - people} | "
            f"场景版本 {len({s.variant_id for s in report.scenes})} | "
            f"待核对 {len(report.pending)} | 连续性警告 {len(report.conflicts)}"
        )
    return 0


def _assets(args: argparse.Namespace) -> int:
    text, mapping, _ = _script_input(args)
    index = extract_assets(text, source_map=mapping)
    output = write_contract_atomic(args.output, index)
    print(
        f"已生成 {output} | {len(index.characters)} 人 | {len(index.scenes)} 场 | {len(index.props)} 个道具候选"
    )
    return 0


def _validate(args: argparse.Namespace) -> int:
    envelope = read_result(args.input)
    result = envelope.result
    print(
        f"契约有效 | schema {envelope.schema_version} | "
        f"{len(result.parse.scenes)} 场 | {result.storyboard.total_shots} 镜"
    )
    return 0


def _schemas(args: argparse.Namespace) -> int:
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    models: dict[str, type[BaseModel]] = {
        "parse-result": ParseResult,
        "storyboard": Storyboard,
        "pipeline-result": PipelineResult,
        "export-envelope": ExportEnvelope,
        "project-library": ProjectLibrary,
        "asset-index": AssetIndex,
        "script-document": ScriptDocument,
        "identity-review": ReviewSheet,
        "continuity": ContinuityReport,
        "asset-pack": AssetPack,
        "card-edits": EditSheet,
        "pack-diff": PackDiff,
        "beat-plan": BeatPlan,
        "timing-plan": TimingPlan,
        "camera-plan": CameraPlan,
        "blocking-plan": BlockingPlan,
        "blocking-layout": BlockingOptions,
        "production-plan": ProductionPlan,
        "production-options": ProductionOptions,
        "production-media": MediaManifest,
        "director-edits": DirectorSheet,
        "director-book": DirectorBook,
        "director-preview": Revision,
        "lighting-plan": LightingPlan,
        "light-options": LightOptions,
        "grade-plan": GradePlan,
        "grade-options": GradeOptions,
        "acting-plan": ActingPlan,
        "acting-options": ActingOptions,
        "sound-plan": SoundPlan,
        "sound-options": SoundOptions,
        "style-profile": StyleProfile,
        "style-options": StyleOptions,
        "style-plan": StylePlan,
        "workbench-shot": ShotView,
        "workbench-preview": ChangePreview,
        "workbench-receipt": CommitReceipt,
    }
    for name, model in models.items():
        destination = output / f"{name}.schema.json"
        destination.write_text(
            json.dumps(model.model_json_schema(), ensure_ascii=False, indent=2, sort_keys=True)
            + "\n",
            encoding="utf-8",
        )
        print(destination)
    return 0


def _add_project_commands(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--library", required=True, type=Path, help="指定项目库 JSON 路径")
    parser.set_defaults(handler=_project)
    actions = parser.add_subparsers(dest="action", required=True)

    create = actions.add_parser("new", help="新建并切换到该项目")
    create.add_argument("title")
    edit = actions.add_parser("edit", help="修改指定项目，省略 ID 则修改当前项目")
    edit.add_argument("--title")
    edit.add_argument("--notes")
    edit.add_argument("--pin", action=argparse.BooleanOptionalAction)
    for command in (create, edit):
        command.add_argument("--script", type=Path, help="剧本文件或已导入文档")
        command.add_argument("--encoding", choices=ENCODINGS, default="auto")
        _add_engine_arguments(command)

    listing = actions.add_parser("list", help="列出项目，星号表示当前项目")
    listing.add_argument("--query", default="", help="搜索标题或备注")
    listing.add_argument("--sort", choices=["name", "created", "updated"], default="updated")
    actions.add_parser("switch", help="切换当前项目").add_argument("id")
    actions.add_parser("delete", help="按完整 ID 删除项目，至少保留一个").add_argument("id")
    duplicate = actions.add_parser("copy", help="复制但不切换项目")
    export = actions.add_parser("export", help="导出整库，传入 --id 只导出一个项目")
    export.add_argument("-o", "--output", required=True, type=Path)
    actions.add_parser("import", help="恢复或追加导入项目备份").add_argument("input", type=Path)
    build = actions.add_parser("build", help="用已保存的剧本和参数重新生成结果")
    build.add_argument("-o", "--output", required=True, type=Path)
    for command in (edit, duplicate, export, build):
        command.add_argument("--id", help="完整项目 ID")


def _project(args: argparse.Namespace) -> int:
    store = ProjectStore(args.library)
    if args.action == "new":
        script = _document(args.script, args) if args.script is not None else ""
        project = store.create(args.title, script=script, options=_options(args))
        print(f"已创建并切换：{project.id}")
    elif args.action == "list":
        library = store.read()
        for project in library.search(args.query, sort=args.sort):
            active = "*" if project.id == library.active_id else " "
            pin = "[置顶] " if project.pinned else ""
            print(f"{active} {project.id}  {pin}{project.title}")
    elif args.action == "edit":
        changes = _option_changes(args)
        if not changes and all(x is None for x in (args.title, args.notes, args.pin, args.script)):
            raise ValueError("请指定要修改的字段")
        project = store.update(
            args.id,
            title=args.title,
            notes=args.notes,
            pinned=args.pin,
            script=_document(args.script, args) if args.script is not None else None,
            options=changes or None,
        )
        print(f"已保存：{project.id}")
    elif args.action == "switch":
        print(f"当前项目：{store.switch(args.id).id}")
    elif args.action == "copy":
        print(f"已复制：{store.duplicate(args.id).id}")
    elif args.action == "delete":
        print(f"已删除，当前项目：{store.delete(args.id)}")
    elif args.action == "export":
        print(f"已导出：{store.export(args.output, project_id=args.id)}")
    elif args.action == "import":
        report = store.import_backup(args.input)
        print(f"已导入 {report.count} 个项目，当前项目：{report.active_id}")
        if report.from_browser:
            print(
                "旧版仅迁移剧本、标题、备注、置顶和支持的参数；未导入网关配置、缓存、资产和任务。请保留原备份。"
            )
    elif args.action == "build":
        project = store.read().get(args.id)
        if not project.script.strip():
            raise ValueError("项目缺少剧本，请先使用 edit --script 导入")
        result = generate(project.script, project.options, source_map=project.source_map)
        output = write_json_atomic(args.output, result_envelope(result, project.source_map))
        print(
            f"已生成 {output} | {len(result.parse.episodes)} 集 | {result.storyboard.total_shots} 镜"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jiang", description="匠之剧场：确定性短剧解析与分镜引擎")
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest = subparsers.add_parser("ingest", help="解码剧本，输出带来源映射的规范文档")
    ingest.add_argument("input")
    ingest.add_argument("-o", "--output", required=True)
    ingest.set_defaults(handler=_ingest)

    trace = subparsers.add_parser("trace", help="从分镜结果反查来源位置")
    trace.add_argument("input")
    trace.add_argument("--source", type=Path, help="可选：重新读取原文件，核对内容及来源坐标")
    trace.add_argument("--encoding", choices=ENCODINGS, default="auto")
    selector = trace.add_mutually_exclusive_group(required=True)
    selector.add_argument("--shot", type=int, help="全剧镜头 ID")
    selector.add_argument("--line", type=int, help="规范文本行号")
    trace.set_defaults(handler=_trace)

    build = subparsers.add_parser("build", help="从剧本或规范文档生成带来源的结果")
    build.add_argument("input")
    build.add_argument("-o", "--output", required=True)
    _add_engine_arguments(build)
    build.add_argument("--overwrite", action="store_true")
    build.set_defaults(handler=_build)

    batch = subparsers.add_parser("batch", help="批量处理剧本库，保持目录结构")
    batch.add_argument("input_dir")
    batch.add_argument("output_dir")
    selection = batch.add_mutually_exclusive_group()
    selection.add_argument("--pattern", default="*.txt")
    selection.add_argument("--all-formats", action="store_true", help="处理所有支持的格式")
    _add_engine_arguments(batch)
    batch.add_argument("--overwrite", action="store_true")
    batch.set_defaults(handler=_batch)

    _add_project_commands(subparsers.add_parser("project", help="管理本地项目库及备份"))
    add_workspace_commands(
        subparsers.add_parser("workspace", help="第五部分 B：SQLite 工作区、无损导入与备份")
    )
    add_api_commands(subparsers.add_parser("api", help="第五部分 C：本地回环 HTTP API"))
    add_mcp_commands(subparsers.add_parser("mcp", help="第五部分 D：外部 Agent 的只读 MCP 工具"))
    add_agent_bridge_commands(
        subparsers.add_parser("agent", help="第五部分 E：受控 Agent Bridge（只读 MCP stdio）")
    )
    add_timing_commands(
        subparsers.add_parser("timing", help="第三部分 B：语速、分段与逐镜排时"), _script_input
    )

    add_camera_commands(
        subparsers.add_parser("camera", help="第三部分 C：摄影决策、证据追溯及方案对照"),
        _script_input,
    )
    add_blocking_commands(
        subparsers.add_parser("blocking", help="第三部分 D：平面调度、视线与轴线核对"),
        _script_input,
    )
    add_production_commands(
        subparsers.add_parser("production", help="第三部分 E：生成组、素材清单与离线预检"),
        _script_input,
    )
    add_workbench_commands(
        subparsers.add_parser("workbench", help="第五部分 A：本机单镜审阅与确认提交")
    )
    add_director_commands(
        subparsers.add_parser("director", help="第三部分 F：导演修订、锁镜、预览和历史恢复")
    )
    add_lighting_commands(
        subparsers.add_parser("lighting", help="第四部分 A：场景光源、灯态与逐片照明"),
        _script_input,
    )
    add_grade_commands(
        subparsers.add_parser("grade", help="第四部分 B：剧情情绪曲线与动态影调"), _script_input
    )
    add_acting_commands(
        subparsers.add_parser("acting", help="第四部分 C：出镜角色、表演提示与接戏"), _script_input
    )
    add_sound_commands(
        subparsers.add_parser("sound", help="第四部分 D：对白、声源与停顿安排"), _script_input
    )
    add_style_commands(
        subparsers.add_parser("style", help="第四部分 E：视觉风格、场镜覆盖和对照"), _script_input
    )
    assets = subparsers.add_parser("assets", help="离线提取人物、场景和道具依据")
    continuity = subparsers.add_parser("continuity", help="核对跨集身份、场景版本和连续性")
    continuity.add_argument("--template", action="store_true", help="仅输出可编辑的人工确认表")
    continuity.add_argument("--review", type=Path, help="应用本剧本的人工确认表")
    continuity.set_defaults(handler=_continuity)
    beats = subparsers.add_parser("beats", help="第三部分 A：节拍拆分、来源核对和报告")
    actions = beats.add_subparsers(dest="action", required=True)
    plan = actions.add_parser("plan", help="把一份剧本拆分成可追溯叙事单元")
    plan.add_argument("--reconcile", type=Path, help="逐镜核对已有分镜结果")
    plan.add_argument("--pack", type=Path, help="与该分镜同源的资产包，需同时提供 --reconcile")
    plan.add_argument(
        "--strict", action="store_true", help="要求 --reconcile，并按原参数重建分镜逐项比对"
    )
    check = actions.add_parser("check", help="校验节拍计划，可用原稿、分镜与资产包复算")
    check.add_argument("input", type=Path, help="节拍计划 JSON")
    check.add_argument("--source", type=Path, help="原剧本或规范文档")
    check.add_argument("--result", type=Path, help="计划关联的原分镜结果")
    check.add_argument("--pack", type=Path, help="计划关联的原资产包")
    check.set_defaults(handler=_beat_check)

    report = actions.add_parser("report", help="将节拍计划导出为 Markdown")
    report.add_argument("input", type=Path, help="BeatPlan JSON")
    report.add_argument("-o", "--output", required=True, type=Path)
    report.set_defaults(handler=_beat_markdown)
    plan.set_defaults(handler=_beats)

    pack = subparsers.add_parser("pack", help="资产提示词包：生成、修订、导出和版本对照")
    pack.set_defaults(handler=_pack)
    actions = pack.add_subparsers(dest="action", required=True)
    produce = actions.add_parser("build", help="生成或重建资产包与分镜引用")
    identity = produce.add_mutually_exclusive_group()
    identity.add_argument("--review", type=Path, help="本剧本对应的身份确认表")
    identity.add_argument("--continuity", type=Path, help="已核对的连续性报告，使用前与原文复核")
    produce.add_argument("--previous", type=Path, help="上一版资产包，继承决定、修订和锁定")
    produce.add_argument("--edits", type=Path, help="从上一版导出的修订表")
    produce.add_argument("--strict", action="store_true", help="身份未确认或存在连续性警告时停止")
    _add_engine_arguments(produce)
    for name, description in (
        ("template", "导出人工修订模板"),
        ("export", "导出可阅读的 Markdown"),
        ("diff", "对照两个版本"),
        ("check", "校验资产包及可选的分镜结果"),
    ):
        action = actions.add_parser(name, help=description)
        action.add_argument("pack", type=Path)
        if name == "check":
            action.add_argument("--result", type=Path, help="另行生成的分镜结果")
        else:
            action.add_argument("-o", "--output", required=True, type=Path)
        if name == "diff":
            action.add_argument("other", type=Path)
    for command in (assets, continuity, produce, plan):
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument("input", nargs="?", help="剧本或规范文档")
        source.add_argument("--library", type=Path, help="本地项目库")
        command.add_argument("--id", help="项目 ID，默认当前项目")
        command.add_argument("-o", "--output", required=True, type=Path)
    for command in (build, batch, assets, ingest, continuity, produce, plan, check):
        command.add_argument(
            "--encoding", choices=ENCODINGS, default="auto", help="文本默认 UTF-8 或 BOM 识别"
        )
    assets.set_defaults(handler=_assets)

    validate = subparsers.add_parser("validate", help="严格校验已有结果文件")
    validate.add_argument("input")
    validate.set_defaults(handler=_validate)

    schemas = subparsers.add_parser("schemas", help="生成公开 JSON Schema")
    schemas.add_argument("--out", default="schemas")
    schemas.set_defaults(handler=_schemas)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except ValidationError as exc:
        # Never echo Pydantic input values: they may include an entire script or backup.
        print(
            f"错误：数据契约校验失败（{exc.error_count()} 处），请检查字段、类型和取值范围",
            file=sys.stderr,
        )
        return 2
    except (InputSecurityError, OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
