"""The settings of a batch and its source-relative exceptions."""
from __future__ import annotations

from copy import copy, deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any

from . import operation_model as model


@dataclass
class FileGroup:
    files: list[Path]
    parameters: dict[str, Any]


def fields_for(form: model.Form) -> set[str]:
    policy = getattr(form.node, "file_settings", {})
    when = policy.get("when")
    if when and not form.holds(when):
        return set()
    return set(policy.get("fields", ())) & {model.field_id(field) for field in model.form_fields(form.node)}


def editable_form(common: model.Form) -> model.Form:
    form = copy(common)
    form.values = deepcopy(common.values)
    form.applied = dict(common.applied)
    return form


def keep_batch_values(common: model.Form, individual: model.Form, allowed: set[str]) -> None:
    # Presets may set the input filter or the encoder. Those controls belong to the batch.
    for key in individual.values.keys() - allowed:
        if key in common.values:
            individual.values[key] = common.values[key]
    individual.draw()


def with_settings(common: model.Form, changes: dict[str, Any], allowed: set[str]) -> model.Form:
    form = editable_form(common)
    if changes:
        form.fill(changes)
        keep_batch_values(common, form, allowed)
    return form


def differences(common: model.Form, individual: model.Form, allowed: set[str]) -> dict[str, Any]:
    return {key: individual.values[key] for key in sorted(allowed & individual.values.keys())
            if individual.values[key] != common.actual(key)}


def source_files(form: model.Form) -> list[Path]:
    from system_core.services import media_service as media

    params = form.parameters()
    service = form.node.service.rsplit(":", 1)[-1]
    if service == "remux_media":
        extensions = media._remux_candidate_extensions(media._remux_stream_mode(params))
    elif service == "audio_process":
        extensions = media._audio_source_extensions(params)
    else:
        extensions = media._normalize_extensions(media._as_list(params.get("input_formats"))) or media.ENCODE_SOURCE_EXTENSIONS
    return media._media_files(form.source, extensions)


def relative_name(source: Path, file: Path) -> str:
    return file.name if source.is_file() else file.relative_to(source).as_posix()


def read_groups(path: Path, common: model.Form, parameters: dict[str, Any], language: str) -> list[FileGroup]:
    allowed = fields_for(common)
    if not allowed:
        raise ValueError(f"{common.node.id!r} does not accept --file-params in this mode")
    loaded = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(loaded, dict):
        raise ValueError("--file-params expects an object of source-relative paths and field changes")
    if not loaded:
        return []
    files = source_files(common)
    names = {os.path.normcase(relative_name(common.source, file).replace("/", os.sep)): file for file in files}
    variants = {}
    for name, changes in loaded.items():
        relative = Path(name)
        file = names.get(os.path.normcase(str(relative)))
        if not relative.parts or relative.anchor or ".." in relative.parts or file is None or file in variants:
            raise ValueError(f"--file-params: unknown or repeated source file {name!r}")
        if not isinstance(changes, dict):
            raise ValueError(f"--file-params {name!r}: field values are expected")
        unknown = changes.keys() - allowed
        if unknown:
            raise ValueError(f"--file-params {name!r}: fields are unavailable: " + ", ".join(sorted(unknown)))
        wrong = model.wrong_choices(common.node, changes, common.root, language)
        if wrong:
            raise ValueError(f"{name}: " + "; ".join(wrong))
        form = with_settings(common, changes, allowed)
        refusal = form.refusal(language)
        if refusal:
            raise ValueError(f"{name}: {refusal}")
        # Only allowed fields can differ, including when the call forced a dry run.
        effective = form.parameters()
        variants[file] = {**parameters, **{key: effective[key] for key in allowed if key in effective}}
    if parameters.get("limit_first_file"):
        files = files[:1]
    groups: list[FileGroup] = []
    for file in files:
        effective = variants.get(file, parameters)
        if not groups or groups[-1].parameters != effective:
            groups.append(FileGroup([], effective))
        groups[-1].files.append(file)
    return groups
