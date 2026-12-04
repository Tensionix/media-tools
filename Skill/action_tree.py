"""Render the skill's action tree and run its ordered plans through the media CLI."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = Path(__file__).with_name("action-tree.html")
ENGINE = ROOT / "system_core" / "cli.py"
SCHEMA = "audion-media-tools-chain/v1"
PICKERS = ("source-file", "source-folder", "target-folder", "lut-file")
DROP_FIELDS = {
    "trim_file", "trim_player", "mpv_transport", "overwrite", "dry_run", "youtube_dry_run",
    "download_archive", "cookies_path", "pre_gamma", "script_preset",
}
SECTION_ORDER = ("cut", "audio", "encode", "package", "rate", "color", "download")
SECTION_NAMES = {
    "cut": ("Cut", "Нарезка"), "audio": ("Audio", "Аудио"),
    "encode": ("Encoding", "Кодирование"), "package": ("Remux and subtitles", "Упаковка и субтитры"),
    "rate": ("Frame rate", "Частота кадров"), "color": ("Color", "Цвет"),
    "download": ("Download", "Скачивание"), "inspect": ("Media info", "Сведения о файлах"),
}
ACTION_NAMES = {
    "cut/keep": ("Keep a clip", "Оставить фрагмент"),
    "cut/cut": ("Remove a clip", "Удалить фрагмент"),
    "cut/split": ("Split into parts", "Разделить на части"),
    "audio/extract": ("Extract audio", "Извлечь аудио"),
    "audio/in_video": ("Convert audio in video", "Преобразовать звук в видео"),
    "audio/audio_files": ("Convert audio files", "Конвертировать аудиофайлы"),
    "encode/archive_run": ("Create an archive master", "Сделать архивную копию"),
    "encode/editing_run": ("Prepare for editing", "Подготовить к монтажу"),
    "encode/storage_run": ("Encode for storage", "Сжать для хранения"),
    "encode/delivery_run": ("Encode for delivery", "Подготовить к публикации"),
    "encode/raw_develop_run": ("Develop ProRes RAW", "Проявить ProRes RAW"),
    "package/video": ("Repackage video only", "Переупаковать видео без звука"),
    "package/audio": ("Repackage audio only", "Переупаковать аудио"),
    "package/video_audio": ("Repackage video and audio", "Переупаковать видео и аудио"),
    "package/subtitles_extract": ("Extract subtitles", "Извлечь субтитры"),
    "rate/varispeed": ("Change speed and frame rate", "Изменить скорость и FPS"),
    "rate/conform": ("Conform frame rate", "Привести к заданной частоте"),
    "color/grading_run": ("Apply a LUT", "Применить LUT"),
    "download/best_mp4": ("Download best quality MP4", "Скачать MP4 в лучшем качестве"),
    "download/safe_mp4": ("Download compatible MP4", "Скачать совместимый MP4"),
    "download/video_custom": ("Download video in a chosen format", "Скачать видео в выбранном формате"),
    "download/upload_ready": ("Download for upload", "Скачать для публикации"),
    "download/audio_custom": ("Download audio", "Скачать аудио"),
    "download/subs_only": ("Download subtitles", "Скачать субтитры"),
    "inspect/probe_source": ("Get media overview", "Проверить параметры файлов"),
    "inspect/source_info": ("List audio streams", "Посмотреть аудиодорожки"),
    "download/youtube_formats": ("Check available formats", "Посмотреть форматы по ссылке"),
}
URL_OPS = {"youtube_run", "youtube_formats"}
INFO_OPS = {"probe_source", "source_info", "youtube_formats"}
FORMAT_LABELS = {
    "yuv420p": "4:2:0 · 8 bit", "yuv420p10le": "4:2:0 · 10 bit",
    "yuv422p": "4:2:2 · 8 bit", "yuv422p10le": "4:2:2 · 10 bit",
}

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from system_core.core.lut_cache import LUT_EXTENSIONS, resolve_lut_path, scan_luts
from system_core.core.paths import LOGS_ENV, REPORT_ENV, WORKSPACE_ENV
from system_core.core.trim_contract import SPLIT_MAX_POINTS, TRIM_MAX_VARIANTS, parse_seconds, parse_split_interval
from system_core.services.media_service import (
    PURE_AUDIO_EXTENSIONS, TRIM_VIDEO_EXTENSIONS, VIDEO_CONTAINER_EXTENSIONS, _media_files,
)


def json_file(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def engine_args(*args: str) -> list[str]:
    return [sys.executable, "-B", "-X", "utf8", str(ENGINE), *args]


def accepts(section: str, mode: str) -> list[str]:
    if section == "download":
        return ["link"]
    if section in {"cut", "inspect"} or (section == "package" and mode == "audio"):
        return ["video", "audio"]
    return ["audio"] if section == "audio" and mode == "audio_files" else ["video"]


def output_kind(section: str, mode: str) -> str:
    if (section == "audio" and mode != "in_video") or (section, mode) in {
        ("package", "audio"), ("download", "audio_custom"),
    }:
        return "audio"
    if section in {"cut", "inspect"} or mode in {"youtube_formats", "subtitles_extract", "subs_only"}:
        return ""
    return "video"


def catalog(language: str, include_luts: bool = False) -> dict:
    output = subprocess.check_output(engine_args("describe", "--language", language), cwd=ROOT, encoding="utf-8")
    live = json.loads(output)
    lang_index = int(language == "ru")
    title_key = "title_ru" if lang_index else "title"
    raw_sections = {row["id"]: row for row in live["layout"]["sections"]}
    raw_sections["inspect"] = {"id": "inspect", "icon": "scan-search", "modes": [
        {"op": op} for op in live["layout"]["details"] if op in INFO_OPS
    ]}
    for button in live["layout"].get("buttons", []):
        if button["op"] == "youtube_formats" and "download" in raw_sections:
            raw_sections["download"]["modes"].append({"op": button["op"]})

    sections = []
    operations = {}
    order = (*SECTION_ORDER, *(key for key in raw_sections if key not in SECTION_ORDER and key != "inspect"), "inspect")
    for section_id in order:
        if section_id not in raw_sections:
            continue
        section = raw_sections[section_id]
        actions = []
        for mode in section["modes"]:
            op_id = mode["op"]
            op = live["operations"].get(op_id)
            if not op or not op["runs"] or op["kind"] != "safe":
                continue
            variant = str(mode.get("value") or op_id)
            action_id = f"{section_id}/{variant}"
            fixed = {mode["field"]: mode["value"]} if mode.get("field") else {}
            seeds = {"cookies_source": "none"} if op_id in URL_OPS else {}
            fields = []
            for field in op["fields"]:
                key = field["id"]
                if key in DROP_FIELDS or field["hidden"] or field["kind"] in DROP_FIELDS:
                    continue
                if op_id == "youtube_formats" and key not in {"youtube_url", "cookies_source", "youtube_client"}:
                    continue
                if key == "grading_profile":
                    field["presets"] = [p for p in field["presets"]
                                        if str(p["values"].get("script_preset", "")).startswith("ff-grade-lut-only-")]
                if key == "target_codecs" and op_id == "grading_run":
                    field["label"], field["label_ru"] = "Video codecs", "Кодеки видео"
                if key == "pix_fmt":
                    field["label_ru"] = "Формат пикселей"
                    for option in field["options"]:
                        if option["value"] in FORMAT_LABELS:
                            option["label"] = option["label_ru"] = FORMAT_LABELS[option["value"]]
                fields.append(field)
            operations[op_id] = {"fields": fields}
            label = ACTION_NAMES[action_id][lang_index] if action_id in ACTION_NAMES else mode.get(title_key) or op[title_key]
            actions.append({
                "id": action_id, "operation": op_id, "label": label, "accepts": accepts(section_id, variant),
                "fixed": fixed, "defaults": seeds, "quick": op_id in INFO_OPS and not fields,
                "produces": op_id not in INFO_OPS, "outputKind": output_kind(section_id, variant),
            })
        if actions:
            titles = SECTION_NAMES.get(section_id)
            sections.append({"id": section_id, "icon": section["icon"], "actions": actions,
                             "label": titles[lang_index] if titles else section[title_key]})
    return {
        "version": live["version"], "sections": sections, "operations": operations, "paths": live["paths"],
        "audioExtensions": sorted(PURE_AUDIO_EXTENSIONS), "splitLimit": SPLIT_MAX_POINTS, "rowLimit": TRIM_MAX_VARIANTS,
        "luts": [{"path": path, "name": str(Path(path).relative_to(ROOT / "LUTs"))}
                 for path in scan_luts(ROOT)] if include_luts else [],
    }


def local_path(text: Any, default: Path, root: Path = ROOT) -> Path:
    if not isinstance(text, str):
        raise ValueError("The source and target must be path strings.")
    value = text.strip().strip('"')
    return (root / Path(value).expanduser()).resolve() if value else default.resolve()


def render(args: argparse.Namespace) -> int:
    state = json_file(args.state) if args.state else {"schema": SCHEMA, "source": "", "target": "", "steps": []}
    if state.get("schema") != SCHEMA:
        raise ValueError("The file is not an Audion Media Tools chain.")
    if args.source is not None:
        state["source"] = args.source
    if args.target is not None:
        state["target"] = args.target
    update = args.source is not None or args.target is not None

    if args.pick_path:
        mode = args.pick_path
        if mode == "lut-file":
            active = next((step for step in state.get("steps", []) if step.get("key") == state.get("active")), None)
            if active is None or active.get("action") != "color/grading_run":
                raise ValueError("Open the LUT step before choosing a LUT.")
            parameters = active.setdefault("parameters", {})
            start = args.start or parameters.get("lut_file", "")
            default = ROOT / "LUTs"
        else:
            route = "target" if mode == "target-folder" else "source"
            start = args.start or state.get(route, "")
            default = ROOT / ("output" if route == "target" else "input")
        with TemporaryDirectory(prefix="audion-media-picker-") as scratch:
            result = Path(scratch) / "chosen.json"
            app = ROOT / "App" / "AudionMediaTools.exe"
            if not app.is_file():
                raise ValueError("The desktop picker is unavailable. Enter the path in the tree.")
            opened = subprocess.run([str(app), "--pick-path", mode, str(local_path(start, default)),
                                     str(result), args.language], cwd=ROOT, check=False)
            if opened.returncode or not result.is_file():
                raise ValueError("The desktop picker failed. Enter the path in the tree.")
            picked = json.loads(result.read_text(encoding="utf-8"))
        if picked:
            update = True
            if mode == "lut-file":
                parameters["lut_file"] = picked
            else:
                state[route] = picked

    if update:
        state["revision"] = int(state.get("revision", 0)) + 1
    template = TEMPLATE.read_text(encoding="utf-8")
    payload = {"catalog": catalog(args.language, include_luts=True), "state": state, "language": args.language}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    if template.count("__ACTION_TREE_DATA__") != 1:
        raise ValueError("The action tree template has no unique data marker.")
    output = args.out.resolve()
    if output in {TEMPLATE, args.state.resolve() if args.state else None} or output.suffix.lower() != ".html":
        raise ValueError("Choose a separate .html output file.")
    if output.is_relative_to((ROOT / "input").resolve()):
        raise ValueError("The project input is read-only.")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(template.replace("__ACTION_TREE_DATA__", encoded), encoding="utf-8")
    print(output)
    return 0


def check_trim(params: dict) -> None:
    action = params["trim_action"]
    if action == "split" and params.get("trim_split_mode", "points") == "duration":
        parse_split_interval(params.get("trim_split_duration", ""))
        return
    if action == "split":
        points = params.get("trim_points", [])
        if not isinstance(points, list) or not 1 <= len(points) <= SPLIT_MAX_POINTS:
            raise ValueError(f"Enter 1 to {SPLIT_MAX_POINTS} cut points or choose equal parts.")
        times = [parse_seconds(point) for point in points]
        if times[0] <= 0 or any(left >= right for left, right in zip(times, times[1:])):
            raise ValueError("Cut points must be positive and strictly increasing.")
        return
    extra = params.get("trim_rows", [])
    if not isinstance(extra, list) or len(extra) >= TRIM_MAX_VARIANTS:
        raise ValueError(f"Enter at most {TRIM_MAX_VARIANTS} ranges.")
    first = {"start": params.get("trim_start", ""), "end": params.get("trim_end", "")}
    for row in [first, *extra]:
        if not isinstance(row, dict):
            raise ValueError("Each range needs a start and/or an end.")
        start, end = row.get("start"), row.get("end")
        if (not start and not end) or (action == "cut" and (not start or not end)):
            raise ValueError("Enter the timecodes for each range.")
        left = parse_seconds(start) if start else 0
        if end and left >= parse_seconds(end):
            raise ValueError("The end of each range must be after the start.")


def validated_steps(plan: dict, data: dict) -> list[tuple[dict, dict]]:
    if plan.get("schema") != SCHEMA or not isinstance(plan.get("steps"), list) or not plan["steps"]:
        raise ValueError("The file must hold a nonempty Audion Media Tools chain.")
    actions = {a["id"]: a for section in data["sections"] for a in section["actions"]}
    validated = []
    for index, row in enumerate(plan["steps"], 1):
        try:
            action = actions[row["action"]]
            op = action["operation"]
            supplied = row.get("parameters", {})
            if not isinstance(supplied, dict):
                raise ValueError("Parameters must be an object.")
            fields = {f["id"]: f for f in data["operations"][op]["fields"]}
            if op == "trim_run":
                fields.update({key: {} for key in ("trim_start", "trim_end", "trim_points")})
            bad = set(supplied) - fields.keys()
            if bad:
                raise ValueError("Unknown fields: " + ", ".join(sorted(bad)))
            for key, value in supplied.items():
                field = fields[key]
                choices = field.get("presets", field.get("options"))
                if choices is not None:
                    allowed = [item.get("value", item.get("id")) for item in choices]
                    if any(item not in allowed for item in (value if isinstance(value, list) else [value])):
                        raise ValueError(f"Invalid choice for {key}: {value!r}")
            params = {**action["defaults"], **supplied, **action["fixed"]}
            if op == "trim_run":
                check_trim(params)
            if op == "grading_run":
                if not params.get("lut_file"):
                    raise ValueError("Choose a LUT file.")
                lut = resolve_lut_path(ROOT, params["lut_file"])
                if not lut.is_file() or lut.suffix.lower() not in LUT_EXTENSIONS:
                    raise ValueError(f"LUT file is unavailable: {lut}")
                params["lut_file"] = str(lut)
            if op in URL_OPS and not (params.get("youtube_url") or params.get("batch_file")):
                raise ValueError("Enter a link or a link list.")
            validated.append((action, params))
        except (TypeError, AttributeError, KeyError, ValueError) as error:
            raise ValueError(f"Step {index}: {error}") from error
    return validated


def run(args: argparse.Namespace) -> int:
    state = json_file(args.plan)
    steps = validated_steps(state, catalog(args.language))
    original = local_path(state.get("source", ""), ROOT / "input")
    target = local_path(state.get("target", ""), ROOT / "output")
    if steps[0][0]["operation"] not in URL_OPS and not (original.is_file() or original.is_dir()):
        raise ValueError(f"Source is not a file or folder: {original}")
    if target.is_relative_to((ROOT / "input").resolve()) or target.is_relative_to((ROOT / "config").resolve()):
        raise ValueError("The project input and configuration are read-only.")
    if target.exists() and not target.is_dir():
        raise ValueError(f"Target must be a folder: {target}")
    initial_kind = state.get("only", "all")
    if initial_kind not in ("all", "audio", "video"):
        raise ValueError("The initial media type must be all, audio or video.")
    only = {"audio": PURE_AUDIO_EXTENSIONS, "video": VIDEO_CONTAINER_EXTENSIONS}.get(initial_kind, set())
    target.mkdir(parents=True, exist_ok=True)
    job = Path(mkdtemp(prefix="audion-media-", dir=target))
    scratch_root = ROOT / "._runtime"
    scratch_root.mkdir(exist_ok=True)
    summary = {"schema": SCHEMA, "source": str(original), "target": str(job), "outcome": "running", "steps": []}
    receipt = job / "chain-result.json"
    current = original
    status = 0
    print(f"[CHAIN] {job}", flush=True)
    with TemporaryDirectory(prefix="chain-", dir=scratch_root) as temporary:
        scratch = Path(temporary)
        try:
            for number, (action, params) in enumerate(steps, 1):
                op = action["operation"]
                stage = job / f"{number:02d}-{op}"
                record = {"action": action["id"], "input": str(current), "outputs": [], "runs": []}
                summary["steps"].append(record)
                print(f"[STEP {number}/{len(steps)}] {action['label']}", flush=True)
                sources = [current]
                if op == "trim_run" and current.is_dir():
                    formats = TRIM_VIDEO_EXTENSIONS | PURE_AUDIO_EXTENSIONS
                    sources = _media_files(current, formats & only if only else formats)
                    sources = [path for path in sources if not path.is_relative_to(job)]
                    if params.get("limit_first_file"):
                        sources = sources[:1]
                if not sources:
                    raise ValueError(f"No files for {action['label']} in {current}")

                for index, source in enumerate(sources, 1):
                    destination = stage
                    if len(sources) > 1:
                        # A distinct target for each call preserves equally named files and their relative parents.
                        relative = source.relative_to(current)
                        destination = stage / relative.parent / relative.name
                    audit = job / "_reports" / f"{number:02d}" / f"{index:04d}"
                    audit.mkdir(parents=True)
                    settings = scratch / f"params-{number}-{index}.json"
                    result = scratch / f"result-{number}-{index}.json"
                    write_json(settings, params)
                    command = engine_args("run", "--operation", op, "--source", str(source), "--target", str(destination),
                                          "--params", str(settings), "--result", str(result), "--language", args.language)
                    if only and op not in URL_OPS:
                        command.extend(("--only", ",".join(sorted(only))))
                    if args.cancel_file:
                        command.extend(("--cancel-file", str(args.cancel_file.resolve())))
                    env = {**os.environ, LOGS_ENV: str(audit / "logs"), REPORT_ENV: str(audit / "report"),
                           WORKSPACE_ENV: str(scratch / "workspace")}
                    invocation = subprocess.run(command, cwd=ROOT, env=env, check=False)
                    if not result.is_file():
                        raise ValueError(f"The media CLI did not write a result for {action['label']}. See {audit}")
                    saved = audit / "result.json"
                    info = json_file(result)
                    write_json(saved, info)
                    record["runs"].append({"receipt": str(saved), "outcome": info.get("outcome")})
                    if invocation.returncode:
                        status = invocation.returncode
                        break

                record["outputs"] = [str(path) for path in sorted(stage.rglob("*")) if path.is_file()]
                write_json(receipt, summary)
                if status:
                    break
                if action["produces"]:
                    if not record["outputs"]:
                        raise ValueError(f"No files were produced by {action['label']}. See the step report.")
                    current = stage
                    only = set()
            summary["outcome"] = "done" if not status else "stopped" if status == 130 else "failed"
        except (OSError, ValueError) as error:
            summary.update(outcome="failed", message=str(error))
            print(f"[ERROR] {error}", file=sys.stderr)
            status = 1
        except KeyboardInterrupt:
            summary["outcome"] = "stopped"
            status = 130
        finally:
            write_json(receipt, summary)
    print(f"[RESULT] {receipt}", flush=True)
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    view = commands.add_parser("render", help="Render the current catalog as a chat widget")
    view.add_argument("--out", required=True, type=Path)
    view.add_argument("--state", type=Path, help="A JSON chain or a saved dialog state")
    view.add_argument("--source")
    view.add_argument("--target")
    view.add_argument("--pick-path", choices=PICKERS)
    view.add_argument("--start", help="Optional initial location for the native dialog")
    view.set_defaults(handler=render)
    execute = commands.add_parser("run", help="Run a user-approved JSON chain")
    execute.add_argument("--plan", required=True, type=Path)
    execute.add_argument("--cancel-file", type=Path)
    execute.set_defaults(handler=run)
    for command in (view, execute):
        command.add_argument("--language", default="ru", choices=("ru", "en"))
    args = parser.parse_args()
    try:
        return args.handler(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"[ERROR] {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
