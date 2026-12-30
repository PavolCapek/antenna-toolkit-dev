from __future__ import annotations

import json
import logging
import re
import shutil
import stat
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from path_utils import (
    is_url as _is_url,
    resolve_project_path as _resolve_project_path,
    serialize_workspace_path as _serialize_workspace_path,
)

PROJECTS_DIRNAME = "Projects"
PROJECT_FILE_NAME = "project.json"
logger = logging.getLogger(__name__)
CURRENT_PROJECT_SCHEMA_VERSION = 9
BUNDLE_MAX_FILES = 5_000
BUNDLE_MAX_MEMBER_SIZE = 512 * 1024 * 1024
BUNDLE_MAX_TOTAL_SIZE = 2 * 1024 * 1024 * 1024
BUNDLE_MAX_COMPRESSION_RATIO = 200.0
BUNDLE_COPY_CHUNK_SIZE = 1024 * 1024
BUNDLE_MAX_PROJECT_JSON_SIZE = 10 * 1024 * 1024


def normalize_radiation_frequencies(payload: object) -> list[float] | None:
    if payload is None:
        return None
    if not isinstance(payload, list):
        return []
    values: set[float] = set()
    for raw in payload:
        try:
            value = round(float(raw), 6)
        except (TypeError, ValueError):
            continue
        if value > 0:
            values.add(value)
    return sorted(values)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _normalize_ffs_items(payload: object) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        return []
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in payload:
        if isinstance(raw, dict):
            path = str(raw.get("path", "")).strip()
            enabled = bool(raw.get("enabled", True))
            port_label = str(raw.get("port_label", "")).strip()
        else:
            path = str(raw).strip()
            enabled = True
            port_label = ""
        if not path or path in seen:
            continue
        items.append({"path": path, "enabled": enabled, "port_label": port_label})
        seen.add(path)
    return items


def sanitize_project_slug(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name.strip()).strip("_")
    return slug or "project"


def serialize_workspace_path(root: Path, path: str | Path | None) -> str:
    return _serialize_workspace_path(root, path)


def resolve_project_path(root: Path, value: str | Path | None) -> str:
    return _resolve_project_path(root, value)


def is_url(value: str | Path | None) -> bool:
    return _is_url(value)


@dataclass
class ProjectRecord:
    name: str
    slug: str
    schema_version: int = CURRENT_PROJECT_SCHEMA_VERSION
    ffs_items: list[dict[str, Any]] = field(default_factory=list)
    touchstone_file: str = ""
    technical_data_file: str = ""
    settings: dict[str, Any] = field(default_factory=dict)
    presets: dict[str, dict[str, Any]] = field(default_factory=dict)
    active_preset: str = ""
    radiation_pattern_frequencies_ghz: list[float] | None = None
    run_state: dict[str, Any] = field(default_factory=dict)
    technical_data_sheet: str = ""
    align_boresight: bool = False

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ProjectRecord":
        if not isinstance(payload, dict):
            raise ValueError("Project record must be a JSON object.")
        name = str(payload.get("name", "")).strip()
        slug = sanitize_project_slug(str(payload.get("slug", name)))
        raw_version = payload.get("schema_version")
        try:
            schema_version = 1 if raw_version in (None, "") else int(raw_version)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Project schema version must be an integer.") from exc
        ffs_items = _normalize_ffs_items(payload.get("ffs_items", []))
        if not ffs_items:
            ffs_items = _normalize_ffs_items(payload.get("ffs_files", []))
        touchstone_file = str(payload.get("touchstone_file", "")).strip()
        technical_data_file = str(payload.get("technical_data_file", "")).strip()
        settings = payload.get("settings", {})
        if not isinstance(settings, dict):
            settings = {}
        presets = payload.get("presets", {})
        if not isinstance(presets, dict):
            presets = {}
        active_preset = str(payload.get("active_preset", "")).strip()
        radiation_pattern_frequencies_ghz = normalize_radiation_frequencies(
            payload.get("radiation_pattern_frequencies_ghz") if "radiation_pattern_frequencies_ghz" in payload else None
        )
        run_state = payload.get("run_state", payload.get("run_metadata", {}))
        if not isinstance(run_state, dict):
            run_state = {}
        return cls(
            name=name or slug,
            slug=slug,
            schema_version=max(1, schema_version),
            ffs_items=ffs_items,
            touchstone_file=touchstone_file,
            technical_data_file=technical_data_file,
            settings=settings,
            presets={str(key): value for key, value in presets.items() if isinstance(value, dict)},
            active_preset=active_preset,
            radiation_pattern_frequencies_ghz=radiation_pattern_frequencies_ghz,
            run_state=run_state,
            technical_data_sheet=str(payload.get("technical_data_sheet") or "").strip(),
            align_boresight=payload.get("align_boresight") is True,
        )

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema_version": self.schema_version,
            "name": self.name,
            "slug": self.slug,
            "ffs_items": self.ffs_items,
            "touchstone_file": self.touchstone_file,
            "technical_data_file": self.technical_data_file,
            "align_boresight": self.align_boresight,
            "settings": dict(self.settings),
            "presets": {str(key): dict(value) for key, value in self.presets.items()},
            "active_preset": self.active_preset,
            "run_state": self.run_state,
        }
        if self.radiation_pattern_frequencies_ghz is not None:
            payload["radiation_pattern_frequencies_ghz"] = normalize_radiation_frequencies(self.radiation_pattern_frequencies_ghz) or []
        if self.technical_data_sheet:
            payload["technical_data_sheet"] = self.technical_data_sheet
        return payload

    @property
    def ffs_files(self) -> list[str]:
        return [str(item.get("path", "")).strip() for item in self.ffs_items if str(item.get("path", "")).strip()]

    @property
    def enabled_ffs_files(self) -> list[str]:
        return [
            str(item.get("path", "")).strip()
            for item in self.ffs_items
            if str(item.get("path", "")).strip() and bool(item.get("enabled", True))
        ]

    def project_dir(self, root: Path) -> Path:
        return root / PROJECTS_DIRNAME / self.slug

    def project_file(self, root: Path) -> Path:
        return self.project_dir(root) / PROJECT_FILE_NAME

    def record_activity(self, action: str, **extra: Any) -> None:
        history = self.run_state.setdefault("history", [])
        if not isinstance(history, list):
            history = []
            self.run_state["history"] = history
        entry = {"action": action, "at": utc_now_iso()}
        entry.update(extra)
        history.insert(0, entry)
        del history[20:]

    def workbook_path(self, root: Path) -> Path:
        return self.project_dir(root) / f"{self.slug}.xlsx"

    def extract_path(self, root: Path) -> Path:
        return self.project_dir(root) / f"{self.slug}-extracted-data.xlsx"

    def compliance_path(self, root: Path) -> Path:
        return self.project_dir(root) / f"{self.slug}-compliance.xlsx"

    def datasheet_path(self, root: Path) -> Path:
        return self.project_dir(root) / f"{self.slug}-datasheet.pdf"

    def vswr_path(self, root: Path) -> Path:
        return self.project_dir(root) / f"{self.slug}-vswr.svg"


class ProjectStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.projects_dir = self.root / PROJECTS_DIRNAME

    def _rename_slugged_outputs(self, project_dir: Path, original_slug: str, new_slug: str) -> None:
        if not original_slug or original_slug == new_slug or not project_dir.exists():
            return
        candidates = sorted((path for path in project_dir.rglob("*") if path.is_file()), key=lambda path: len(path.parts), reverse=True)
        for path in candidates:
            if not path.name.startswith(original_slug):
                continue
            renamed = path.with_name(path.name.replace(original_slug, new_slug, 1))
            if renamed == path:
                continue
            renamed.parent.mkdir(parents=True, exist_ok=True)
            path.rename(renamed)

    def _bundle_member_output_path(self, target_dir: Path, member: str) -> Path:
        normalized = member.replace("\\", "/")
        parts = normalized.split("/")
        if any(part in {"", ".", ".."} or ":" in part for part in parts):
            raise ValueError("Bundle contains an unsafe member path.")
        relative = normalized.split("/", 1)[1] if "/" in normalized else ""
        if not relative:
            raise ValueError("Bundle contains an invalid member path.")
        out_path = (target_dir / Path(relative)).resolve()
        try:
            out_path.relative_to(target_dir.resolve())
        except ValueError as exc:
            raise ValueError("Bundle contains an unsafe member path.") from exc
        return out_path

    def list_projects(self) -> list[ProjectRecord]:
        if not self.projects_dir.exists():
            return []
        projects: list[ProjectRecord] = []
        for directory in sorted((path for path in self.projects_dir.iterdir() if path.is_dir()), key=lambda item: item.name.lower()):
            project_file = directory / PROJECT_FILE_NAME
            if not project_file.exists():
                continue
            try:
                projects.append(self.load_project(directory.name))
            except (OSError, ValueError, OverflowError, RecursionError):
                logger.warning("Could not read project file: %s", project_file, exc_info=True)
        return sorted(projects, key=lambda item: (item.name.lower(), item.slug.lower()))

    def load_project(self, slug: str) -> ProjectRecord:
        project_file = self.projects_dir / slug / PROJECT_FILE_NAME
        payload = json.loads(project_file.read_text(encoding="utf-8"))
        return ProjectRecord.from_dict(payload)

    def save_project(self, project: ProjectRecord, previous_slug: str | None = None) -> Path:
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        target_dir = project.project_dir(self.root)
        if previous_slug and previous_slug != project.slug:
            source_dir = self.projects_dir / previous_slug
            if target_dir.exists():
                raise FileExistsError(f"Project '{project.name}' already exists.")
            if source_dir.exists():
                source_dir.rename(target_dir)
                self._rename_slugged_outputs(target_dir, previous_slug, project.slug)
        target_dir.mkdir(parents=True, exist_ok=True)
        project_file = target_dir / PROJECT_FILE_NAME
        temporary_file = project_file.with_suffix(f".{uuid4().hex}.tmp")
        try:
            temporary_file.write_text(json.dumps(project.to_dict(), indent=2), encoding="utf-8")
            temporary_file.replace(project_file)
        finally:
            temporary_file.unlink(missing_ok=True)
        return target_dir

    def delete_project(self, slug: str) -> None:
        target_dir = self.projects_dir / slug
        if target_dir.exists():
            shutil.rmtree(target_dir)

    def unique_slug(self, desired_name: str, exclude_slug: str = "") -> str:
        base_slug = sanitize_project_slug(desired_name)
        slug = base_slug
        suffix = 2
        excluded = exclude_slug.lower()
        existing = {project.slug.lower() for project in self.list_projects() if project.slug.lower() != excluded}
        if self.projects_dir.is_dir():
            existing.update(path.name.lower() for path in self.projects_dir.iterdir() if path.name.lower() != excluded)
        while slug.lower() in existing:
            slug = f"{base_slug}_{suffix}"
            suffix += 1
        return slug

    def duplicate_project(self, source_slug: str, new_name: str) -> ProjectRecord:
        source = self.load_project(source_slug)
        new_slug = self.unique_slug(new_name)
        frequencies = source.radiation_pattern_frequencies_ghz
        duplicate = ProjectRecord(
            name=new_name,
            slug=new_slug,
            schema_version=source.schema_version,
            ffs_items=[dict(item) for item in source.ffs_items],
            touchstone_file=source.touchstone_file,
            technical_data_file=source.technical_data_file,
            technical_data_sheet=source.technical_data_sheet,
            align_boresight=source.align_boresight,
            settings=dict(source.settings),
            presets={str(key): dict(value) for key, value in source.presets.items()},
            active_preset=source.active_preset,
            radiation_pattern_frequencies_ghz=frequencies.copy() if frequencies is not None else None,
            run_state={},
        )
        source_dir = source.project_dir(self.root)
        target_dir = duplicate.project_dir(self.root)
        shutil.copytree(source_dir, target_dir)
        self._rename_slugged_outputs(target_dir, source.slug, duplicate.slug)
        duplicate.record_activity("duplicated", source_slug=source_slug)
        self.save_project(duplicate)
        return duplicate

    def export_project_bundle(
        self, slug: str, bundle_path: Path, *, preset_values: dict[str, Any] | None = None,
    ) -> Path:
        project = self.load_project(slug)
        project_dir = project.project_dir(self.root)
        bundle_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in project_dir.rglob("*"):
                if path.is_file():
                    relative = path.relative_to(project_dir).as_posix()
                    arcname = f"{project.slug}/{relative}"
                    if relative == PROJECT_FILE_NAME and project.active_preset and preset_values is not None:
                        project.presets = {project.active_preset: preset_values}
                        archive.writestr(arcname, json.dumps(project.to_dict(), indent=2))
                    else:
                        archive.write(path, arcname=arcname)
        return bundle_path

    def import_project_bundle(self, bundle_path: Path) -> ProjectRecord:
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        staging_dir = self.projects_dir / f".import-{uuid4().hex}"
        try:
            with zipfile.ZipFile(bundle_path, "r") as archive:
                infos = [info for info in archive.infolist() if info.filename and not info.is_dir()]
                if not infos:
                    raise ValueError("Bundle is empty.")
                if len(infos) > BUNDLE_MAX_FILES:
                    raise ValueError(f"Bundle contains more than {BUNDLE_MAX_FILES} files.")

                roots = {info.filename.replace("\\", "/").split("/", 1)[0] for info in infos}
                if len(roots) != 1:
                    raise ValueError("Bundle must contain one consistent top-level project directory.")
                root_prefix = next(iter(roots))
                project_member = f"{root_prefix}/{PROJECT_FILE_NAME}"
                if sum(info.filename.replace("\\", "/") == project_member for info in infos) != 1:
                    raise ValueError("Bundle must contain exactly one project.json at its root.")

                total_size = 0
                for info in infos:
                    normalized_name = info.filename.replace("\\", "/")
                    if info.flag_bits & 0x1:
                        raise ValueError(f"Bundle contains an encrypted member: {normalized_name}")
                    mode = (info.external_attr >> 16) & 0xFFFF
                    file_type = stat.S_IFMT(mode)
                    if file_type not in {0, stat.S_IFREG}:
                        raise ValueError(f"Bundle contains a non-regular member: {normalized_name}")
                    if info.file_size > BUNDLE_MAX_MEMBER_SIZE:
                        raise ValueError(f"Bundle member exceeds the size limit: {normalized_name}")
                    total_size += int(info.file_size)
                    if total_size > BUNDLE_MAX_TOTAL_SIZE:
                        raise ValueError("Bundle exceeds the total uncompressed size limit.")
                    if info.file_size > 0:
                        ratio = info.file_size / max(1, info.compress_size)
                        if ratio > BUNDLE_MAX_COMPRESSION_RATIO:
                            raise ValueError(f"Bundle member has an unsafe compression ratio: {normalized_name}")
                    self._bundle_member_output_path(staging_dir, normalized_name)

                project_info = next(info for info in infos if info.filename.replace("\\", "/") == project_member)
                if project_info.file_size > BUNDLE_MAX_PROJECT_JSON_SIZE:
                    raise ValueError("Bundle project.json exceeds the metadata size limit.")
                with archive.open(project_info, "r") as source:
                    payload = json.loads(source.read(BUNDLE_MAX_PROJECT_JSON_SIZE + 1).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("Bundle project.json root must be an object.")
                project = ProjectRecord.from_dict(payload)
                original_slug = project.slug or sanitize_project_slug(root_prefix)
                project.slug = self.unique_slug(project.name, exclude_slug="")
                if not project.name:
                    project.name = project.slug

                staging_dir.mkdir(parents=True, exist_ok=False)
                for info in infos:
                    normalized_name = info.filename.replace("\\", "/")
                    out_path = self._bundle_member_output_path(staging_dir, normalized_name)
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info, "r") as source, out_path.open("wb") as destination:
                        shutil.copyfileobj(source, destination, length=BUNDLE_COPY_CHUNK_SIZE)

            self._rename_slugged_outputs(staging_dir, original_slug, project.slug)
            project.record_activity("imported", source_slug=original_slug, bundle_name=bundle_path.name)
            (staging_dir / PROJECT_FILE_NAME).write_text(json.dumps(project.to_dict(), indent=2), encoding="utf-8")
            target_dir = project.project_dir(self.root)
            if target_dir.exists():
                raise FileExistsError(f"Project '{project.name}' already exists.")
            staging_dir.replace(target_dir)
            return project
        except Exception:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
            raise
