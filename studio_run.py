from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QMessageBox

from pipeline.commands import (
    append_boresight_options,
    append_shared_frequency_window,
    build_adf_command,
    build_beam_command,
    build_compliance_command,
    build_datasheet_command,
    build_plot_command,
    build_vswr_command,
)
from pipeline.preflight import PreflightIssue, collect_preflight_issues
from pipeline.run_context import RunContext
from project_store import utc_now_iso
from studio_runtime import (
    FULL_PIPELINE_STAGE_KEYS,
    GoogleSheetDownloadError,
    STAGE_DEFINITIONS,
    STAGE_LABELS,
    extract_google_sheet_id,
)
from studio_support import (
    SCRIPT_ADF,
    SCRIPT_BEAM,
    SCRIPT_COMPLIANCE,
    SCRIPT_DATASHEET,
    SCRIPT_EXTRACT,
    SCRIPT_PLOT,
    SCRIPT_VSWR,
    display_workspace_path,
    is_url,
    open_in_file_manager,
    which_python,
)


DATASHEET_STAGES = ("beam", "extract", "plot", "vswr", "datasheet", "adf")
DATASHEET_DEPENDENCIES = {
    "extract": ("beam",),
    "plot": ("beam",),
    "datasheet": ("extract", "plot", "vswr"),
}
SNAPSHOT_CHANGE_REASONS = (
    ("ffs_items", "Far-field files or port labels changed"),
    ("touchstone", "Touchstone file changed"),
    ("technical_data", "Technical data changed"),
    ("technical_data_sheet", "Technical data worksheet changed"),
    ("template_pdf", "PDF template changed"),
    ("radiation_pattern_frequencies_ghz", "Radiation frequencies changed"),
    ("settings", "Project settings changed"),
    ("tool_versions", "Generation tools changed"),
)


class _DownloadSignals(QObject):
    finished = Signal(str, str)


class _TechnicalDataDownload(QRunnable):
    def __init__(self, prepare):
        super().__init__()
        self.prepare = prepare
        self.signals = _DownloadSignals()

    def run(self) -> None:
        try:
            workbook = self.prepare()
        except Exception as exc:
            self.signals.finished.emit("", str(exc) or "The Google Sheet could not be downloaded.")
        else:
            self.signals.finished.emit(workbook, "")


class StudioRunMixin:
    def studio_run_active(self) -> bool:
        return bool(
            self._preparing_desk_run
            or self._current_stage_key
            or self._pending_stage_keys
            or self.proc.running_cmd
            or self.proc.queue
            or self.proc.is_process_active()
        )

    def datasheet_build_plan(self, *, force_pdf: bool = False) -> dict[str, str]:
        """Return the steps to rebuild and the reason for each, in execution order."""
        if not self.active_project_slug:
            return {}
        plan: dict[str, str] = {}
        for key in DATASHEET_STAGES:
            if key == "adf" and plan and not self._adf_frequency_window_valid(self.current_preset_settings()):
                continue
            state = self._stage_state(key)
            status = state.get("status")
            upstream = [stage for stage in DATASHEET_DEPENDENCIES.get(key, ()) if stage in plan]
            if status in {"failed", "cancelled", "blocked", "running"}:
                reason = "The previous build did not finish this step"
            elif not self._stage_output_exists(key):
                reason = "Required output is missing"
            elif self._stage_is_stale(key):
                before = self._stage_saved_snapshot(key)
                after = self._current_stage_snapshot(key)
                reason = next(
                    (message for field, message in SNAPSHOT_CHANGE_REASONS if before.get(field) != after.get(field)),
                    "A prerequisite or its output changed",
                )
            elif upstream:
                reason = "Rebuild after " + self._stage_label_list(upstream)
            elif key == "datasheet" and force_pdf:
                reason = "Refresh requested"
            else:
                continue
            plan[key] = reason
        return plan

    def _confirm_generation_preset(self) -> bool:
        if not self._preset_editor_is_dirty():
            return True
        name = self._preset_editor_name
        assigned = self.project_active_preset
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Unsaved preset changes")
        dialog.setIcon(QMessageBox.Warning)
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText(f"Preset '{name}' has unsaved changes.")
        save = None
        if name == assigned:
            dialog.setInformativeText(
                "Saving updates every project linked to this preset. "
                "Using saved settings keeps your edits as a draft."
            )
            save = dialog.addButton("Save preset and continue", QMessageBox.AcceptRole)
        else:
            dialog.setInformativeText(
                f"This project uses {assigned or 'built-in defaults'}. "
                f"Your edits to '{name}' will remain a draft."
            )
        use_saved = dialog.addButton("Use saved settings", QMessageBox.ActionRole)
        cancel = dialog.addButton(QMessageBox.Cancel)
        dialog.setDefaultButton(cancel)
        dialog.exec()
        choice = dialog.clickedButton()
        dialog.deleteLater()
        if save is not None and choice is save:
            return self.save_preset()
        return choice is use_saved

    def run_desk_datasheet(self, *, force_pdf: bool = False) -> None:
        if self.studio_run_active() or not self._confirm_generation_preset():
            return
        self.clear_derived_path_cache()
        plan = self.datasheet_build_plan(force_pdf=force_pdf)
        if not plan:
            self.refresh_derived_paths()
            return
        issues = self._run_preflight_issues(list(plan))
        if issues:
            self.refresh_derived_paths()
            self._focus_desk_issue(issues[0].code)
            return
        self._desk_run_project = self.active_project_slug
        self._desk_run_plan = plan
        self._desk_manual_steps.clear()
        self._desk_completed_steps.clear()
        self._desk_start_error = ""
        self._preparing_desk_run = True
        self._desk_cancel_preparation = False
        google_source = self.selected_technical_data() if "datasheet" in plan and self.technical_data_is_google_sheet() else ""
        preparation = "Downloading Technical data from Google Sheets…" if google_source else "Preparing generation inputs…"
        self.run_info.setText(preparation)
        self.refresh_derived_paths()
        self._show_run_start_feedback(preparation)
        if google_source:
            worker = _TechnicalDataDownload(lambda: self.prepare_google_technical_data(google_source))
            self._desk_download = worker
            worker.signals.finished.connect(self._finish_desk_google_download, Qt.QueuedConnection)
            QThreadPool.globalInstance().start(worker)
        else:
            self._start_desk_batch()

    def _finish_desk_google_download(self, workbook: str, error: str) -> None:
        self._desk_download = None
        self._start_desk_batch(workbook, error)

    def _start_desk_batch(self, workbook: str | None = None, error: str = "") -> None:
        try:
            if self._desk_cancel_preparation or self._closing_app:
                self.status("Generation cancelled")
                return
            self._desk_start_error = error
            if not error and not self._enqueue_stage_run_sequence(
                list(self._desk_run_plan), batch=True, prepared_workbook=workbook,
            ):
                self._desk_start_error = (
                    self.statusBar().currentMessage() or "Check the selected inputs and try again."
                )
            if self._desk_start_error:
                self.log(self._desk_start_error, color="#ff8a80")
        finally:
            self._preparing_desk_run = False
            self._clear_run_start_feedback_if_idle()
            self.refresh_derived_paths()

    def _technical_data_sheet_name(self) -> str:
        return self._technical_sheet_override or ("Datasheet" if self.technical_data_is_google_sheet() else "")

    def _stage_validation_status(self, stage_key: str) -> tuple[str, list[str]]:
        blockers = self._run_preflight_messages([stage_key])
        if blockers:
            return "Blocked", blockers
        if not self._stage_is_applicable(stage_key):
            return "Not applicable", []
        if self._stage_output_exists(stage_key):
            if self._stage_is_stale(stage_key):
                detail = self._stage_stale_detail(stage_key)
                return "Stale", [detail] if detail else []
            return "Ready", []
        return "Ready to run", []

    def _build_validation_report(self) -> str:
        lines: list[str] = []
        project_name = self.active_project_name or self.active_project_slug or "None"
        lines.append(f"Project: {project_name}")
        lines.append(f"Path: {display_workspace_path(self.project_results_dir())}")
        lines.append("")
        lines.append("Overall preflight")
        overall = self._run_preflight_messages(FULL_PIPELINE_STAGE_KEYS)
        if overall:
            for message in overall:
                lines.append(f"- {message}")
        else:
            lines.append("- All required inputs are valid for a full run.")
        lines.append("")
        lines.append("Stage readiness")
        for stage_key, stage_label in STAGE_DEFINITIONS:
            status, notes = self._stage_validation_status(stage_key)
            lines.append(f"- {stage_label}: {status}")
            for note in notes:
                lines.append(f"  - {note}")
        needed = self._needed_rerun_stage_keys()
        if needed:
            labels = ", ".join(STAGE_LABELS.get(key, key.title()) for key in needed)
            lines.append("")
            lines.append(f"Suggested rerun: {labels}")
        return "\n".join(lines)

    def validate_project(self) -> None:
        if not self.active_project_slug:
            self.status("Create or select a project first")
            QMessageBox.information(self, "Validate Project", "Create or select a project first.")
            return
        report = self._build_validation_report()
        QMessageBox.information(self, "Validate Project", report)
        self.status("Validation report generated")

    def _build_run_context(self, settings=None, touchstone_path: str | None = None) -> RunContext:
        active_settings = settings or self.current_preset_settings()
        return RunContext(
            project_slug=str(self.active_project_slug or ""),
            project_dir=self.project_results_dir(),
            beam_output=self.deduced_beam_output(),
            extract_output=self.deduced_extract_output(),
            datasheet_output=self.deduced_datasheet_output(),
            vswr_output=self.deduced_vswr_output(),
            settings=active_settings,
            align_boresight=self.align_boresight.isChecked(),
            compliance_output=self.deduced_compliance_output(),
            polar_port_labels_json=self.polar_port_labels_json(),
            touchstone_path=str(touchstone_path if touchstone_path is not None else (self.selected_s2p() or "")),
            ffs_cache_dir=self._ffs_cache_dir,
        )

    def set_busy(self, on: bool):
        self.busy.setVisible(on)
        if on:
            self.busy.setRange(0, 0)
        else:
            self.busy.setRange(0, 100)
            self.busy.setValue(0)

    def set_progress(self, value: int | None):
        if value is None:
            self.busy.setRange(0, 0)
        else:
            if self.busy.maximum() != 100:
                self.busy.setRange(0, 100)
            self.busy.setValue(value)

    def _show_run_start_feedback(self, label: str) -> None:
        self._clear_live_run_progress()
        self._reset_live_stage_progress("", label)
        self.set_busy(True)
        self.run_info.setText(label)
        self.status(label)
        QCoreApplication.processEvents()

    def _clear_run_start_feedback_if_idle(self) -> None:
        if self.proc.running_cmd or self.proc.queue or self._pending_stage_keys or self._current_stage_key:
            return
        self._clear_live_run_progress()
        self.set_busy(False)
        self.run_info.setText("Idle")
        self.refresh_derived_paths()

    def on_proc_progress(self, payload: dict[str, object]) -> None:
        stage_key = str(payload.get("stage", "")).strip().lower()
        if not stage_key:
            stage_key = self._current_stage_key
        if self._current_stage_key and stage_key and stage_key != self._current_stage_key:
            return
        try:
            current = int(payload.get("current", 0))
            total = int(payload.get("total", 0))
        except (TypeError, ValueError):
            return
        if total <= 0:
            return
        self._live_stage_progress_key = stage_key or self._current_stage_key
        self._live_stage_progress_total = max(1, total)
        self._live_stage_progress_current = max(0, min(self._live_stage_progress_total, current))
        self._live_stage_progress_label = str(payload.get("label", "")).strip()
        self._sync_live_progress_bar()
        self.request_derived_paths_refresh()

    def on_proc_progress_percent(self, pct: int) -> None:
        if not self._current_stage_key:
            self.set_progress(pct)
            return
        self._live_stage_progress_key = self._current_stage_key
        self._live_stage_progress_total = 100
        self._live_stage_progress_current = max(0, min(100, int(pct)))
        if not self._live_stage_progress_label:
            self._live_stage_progress_label = "Working"
        self._sync_live_progress_bar()
        self.request_derived_paths_refresh()

    def log(self, text: str, color: str | None = None, channel: str | None = None):
        if color:
            safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            self.console.appendHtml(f'<pre style="color:{color}; margin:0">{safe}</pre>')
        else:
            self.console.appendPlainText(text)
        self.console.moveCursor(QTextCursor.End)
        if channel:
            self._line_count = getattr(self, "_line_count", 0) + text.count("\n")
            self._update_run_info()

    def status(self, msg: str):
        self.statusBar().showMessage(msg, 4500)

    def _missing_enabled_ffs(self) -> list[str]:
        return [path for path in self.selected_ffs() if not self._cached_path_exists(Path(path))]

    def _run_preflight_issues(self, stage_keys: list[str]) -> list[PreflightIssue]:
        cache_key = f"preflight:{','.join(stage_keys)}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached
        if self.active_project_slug and self.project_active_preset and self.project_active_preset not in self.global_presets:
            issues = [PreflightIssue("missing_preset", f"Choose a preset. '{self.project_active_preset}' is missing.")]
            self._cache_set(cache_key, issues)
            return issues
        settings = self.current_preset_settings()
        enabled_ffs = self.selected_ffs()
        missing_ffs = self._missing_enabled_ffs()
        s2p = self.selected_s2p()
        technical_data = self.selected_technical_data()
        technical_data_is_google_sheet = self.technical_data_is_google_sheet()
        technical_data_exists = bool(technical_data) and not is_url(technical_data) and self._cached_path_exists(Path(technical_data))
        touchstone_ready = bool(s2p) and self._cached_path_exists(Path(s2p))
        template_path = self.selected_datasheet_template_path()
        issues = collect_preflight_issues(
            stage_keys=stage_keys,
            has_active_project=bool(self.active_project_slug),
            enabled_ffs=enabled_ffs,
            missing_ffs_display=[display_workspace_path(path) for path in missing_ffs],
            touchstone_selected=bool(s2p),
            touchstone_ready=touchstone_ready,
            touchstone_display=display_workspace_path(s2p) if s2p else "",
            technical_data=str(technical_data or ""),
            technical_data_is_url=is_url(technical_data),
            technical_data_is_google_sheet=technical_data_is_google_sheet,
            google_sheet_has_id=bool(extract_google_sheet_id(technical_data)) if technical_data_is_google_sheet else False,
            google_sheets_auth_configured=self.google_sheets_auth_configured(),
            technical_data_exists=technical_data_exists,
            technical_data_display=display_workspace_path(technical_data) if technical_data else "",
            template_exists=self._cached_path_exists(template_path),
            template_display=display_workspace_path(template_path),
            frequency_window_valid=settings.shared_frequency_window_valid,
            align_boresight=self.align_boresight.isChecked(),
            compliance_frequency_window_valid=self._adf_frequency_window_valid(settings),
            beam_output_exists=self._cached_path_exists(self.deduced_beam_output()),
            beam_stage_stale="plot" in stage_keys and "beam" not in stage_keys and self._stage_is_stale("beam"),
            extract_output_exists=self._cached_path_exists(self.deduced_extract_output()),
            extract_stage_stale=self._stage_is_stale("extract"),
            plot_output_exists=self._stage_output_exists("plot"),
            plot_stage_stale=self._stage_is_stale("plot"),
            compliance_sector_width=settings.compliance_sector_width,
            compliance_sector_center_available=(
                settings.compliance_sector_center > 0
                or (settings.compliance_fmin > 0 and settings.compliance_fmax > 0)
            ),
        )
        if "datasheet" in stage_keys and technical_data and self._technical_sheet_override:
            sheets = self.local_technical_sheet_names()
            if sheets and self._technical_sheet_override not in sheets:
                issues.append(PreflightIssue(
                    "invalid_technical_data_sheet",
                    f"The saved worksheet '{self._technical_sheet_override}' is missing. Choose the workbook again to use its first worksheet.",
                ))
        self._cache_set(cache_key, issues)
        return issues

    @staticmethod
    def _adf_frequency_window_valid(settings) -> bool:
        return settings.compliance_fmin <= 0 or settings.compliance_fmax <= 0 or settings.compliance_fmax > settings.compliance_fmin

    def _run_preflight_messages(self, stage_keys: list[str]) -> list[str]:
        return [issue.message for issue in self._run_preflight_issues(stage_keys)]

    def _run_preflight_passes(self, stage_keys: list[str], title: str, *, preset_checked: bool = False) -> bool:
        if self.studio_run_active():
            self.status("Wait for the current run to finish")
            return False
        if not preset_checked and not self._confirm_generation_preset():
            return False
        messages = self._run_preflight_messages(stage_keys)
        if not messages:
            return True
        message = "\n".join(f"- {text}" for text in messages)
        QMessageBox.warning(self, title, f"Fix these items before running:\n\n{message}")
        self.status(messages[0])
        return False

    def _detect_stage_key(self, args: list[str]) -> str:
        names = {Path(str(arg)).name.lower() for arg in args}
        mapping = {
            Path(SCRIPT_BEAM).name.lower(): "beam",
            Path(SCRIPT_ADF).name.lower(): "adf",
            Path(SCRIPT_COMPLIANCE).name.lower(): "compliance",
            Path(SCRIPT_EXTRACT).name.lower(): "extract",
            Path(SCRIPT_DATASHEET).name.lower(): "datasheet",
            Path(SCRIPT_PLOT).name.lower(): "plot",
            Path(SCRIPT_VSWR).name.lower(): "vswr",
        }
        for script_name, stage_key in mapping.items():
            if script_name in names:
                return stage_key
        return ""

    def _enqueue_stage(self, stage_key: str, args: list[str]) -> None:
        self._record_enqueued_steps([stage_key])
        self._pending_stage_keys.append(stage_key)
        self._live_run_total_stages += 1
        self.proc.enqueue(args)
        self.refresh_derived_paths()

    def _enqueue_stage_batch(self, stage_commands: list[tuple[str, list[str]]]) -> None:
        commands = [(stage_key, args) for stage_key, args in stage_commands if args]
        if not commands:
            return
        keys = [stage_key for stage_key, _args in commands]
        self._record_enqueued_steps(keys)
        self._pending_stage_keys.extend(keys)
        self._live_run_total_stages += len(commands)
        self.proc.enqueue_many([args for _stage_key, args in commands])
        self.refresh_derived_paths()

    def _record_enqueued_steps(self, keys: list[str]) -> None:
        idle = not (self.proc.running_cmd or self.proc.queue or self._pending_stage_keys or self._current_stage_key)
        if idle:
            self._clear_live_run_progress()
        if self._preparing_desk_run:
            return
        if idle:
            self._desk_run_project = self.active_project_slug
            self._desk_run_plan.clear()
            self._desk_manual_steps.clear()
            self._desk_completed_steps.clear()
            self._desk_start_error = ""
        self._desk_manual_steps.extend(key for key in keys if key not in self._desk_manual_steps)

    def cancel_run(self) -> None:
        if self._preparing_desk_run and not (self.proc.running_cmd or self.proc.queue):
            self._desk_cancel_preparation = True
            self.run_info.setText("Cancelling preparation…")
            self.refresh_derived_paths()
            return
        if not (self.proc.running_cmd or self.proc.queue):
            return
        stage_key = self._current_stage_key
        if stage_key:
            stage_state = self._stage_state(stage_key)
            stage_state["status"] = "cancelled"
            stage_state["last_finished_at"] = utc_now_iso()
            self._append_history("cancelled", stage_key, reason="user")
        self._pending_stage_keys = []
        self._current_stage_key = ""
        self._run_cancelled = True
        self._clear_live_run_progress()
        self.proc.running_cmd = None
        self.proc.queue.clear()
        self.proc.stop()
        self.save_active_project()
        self.refresh_derived_paths()

    def open_stage_output(self, stage_key: str) -> None:
        target = self._stage_output_target(stage_key)
        if stage_key != "plot" and not target.exists():
            self.status("Generate that output first")
            return
        if stage_key == "plot" and not self._stage_output_exists("plot"):
            self.status("Generate the plots first")
            return
        open_in_file_manager(target)

    def _enqueue_stage_run_sequence(
        self, stage_keys: list[str], *, batch: bool = False, prepared_workbook: str | None = None,
    ) -> bool:
        technical_data_workbook = prepared_workbook
        if "datasheet" in stage_keys and prepared_workbook is None:
            try:
                technical_data_workbook = self.prepare_technical_data_workbook()
            except GoogleSheetDownloadError as exc:
                if not batch:
                    self.log(str(exc), color="#ff8a80")
                self.status(str(exc))
                return False
        settings = self.current_preset_settings()
        context = self._build_run_context(settings=settings)
        commands: list[tuple[str, list[str]]] = []
        for stage_key in stage_keys:
            if stage_key == "beam":
                args = build_beam_command(
                    python_executable=which_python(), script_path=SCRIPT_BEAM,
                    ffs_paths=self.selected_ffs(), context=context, include_adf=False,
                )
            elif stage_key == "adf":
                args = build_adf_command(
                    python_executable=which_python(), script_path=SCRIPT_ADF,
                    ffs_paths=self.selected_ffs(), context=context,
                )
            elif stage_key == "compliance":
                args = build_compliance_command(
                    python_executable=which_python(),
                    script_path=SCRIPT_COMPLIANCE,
                    ffs_paths=self.selected_ffs(),
                    context=context,
                )
            elif stage_key == "extract":
                args = self.build_extract_args()
                if not args:
                    self.status("Extract is not ready to run")
                    return False
            elif stage_key == "plot":
                args = build_plot_command(
                    python_executable=which_python(),
                    script_path=SCRIPT_PLOT,
                    context=context,
                    reuse_unchanged=True,
                )
            elif stage_key == "vswr":
                args = build_vswr_command(
                    python_executable=which_python(),
                    script_path=SCRIPT_VSWR,
                    context=context,
                )
            elif stage_key == "datasheet":
                args = build_datasheet_command(
                    python_executable=which_python(),
                    script_path=SCRIPT_DATASHEET,
                    template_path=self.selected_datasheet_template_path(),
                    technical_data_workbook=technical_data_workbook,
                    technical_data_sheet=self._technical_data_sheet_name(),
                    project_name=self.active_project_name,
                    metadata_author=self.selected_pdf_metadata_author(),
                    radiation_frequencies_ghz=self.radiation_frequencies_arg(),
                    context=context,
                )
            else:
                continue
            commands.append((stage_key, args))
        self._save_project_if_dirty()
        if batch:
            self._enqueue_stage_batch(commands)
        else:
            for stage_key, args in commands:
                self._enqueue_stage(stage_key, args)
        return True

    def run_needed_outputs(self) -> None:
        if not self.active_project_slug:
            self.status("Create or select a project first")
            return
        if self.studio_run_active():
            self.status("Wait for the current run to finish")
            return
        if not self._confirm_generation_preset():
            return
        stage_keys = self._needed_rerun_stage_keys()
        if not stage_keys:
            self.status("No failed or stale outputs need rerun")
            return
        if not self._run_preflight_passes(stage_keys, "Run Needed Preflight", preset_checked=True):
            return
        if self._enqueue_stage_run_sequence(stage_keys):
            labels = ", ".join(STAGE_LABELS.get(key, key.title()) for key in stage_keys)
            self.status(f"Queued needed outputs: {labels}")

    def delete_stage_output(self, stage_key: str) -> None:
        files = [path for path in self._stage_output_files(stage_key) if path.exists()]
        stage_dirs = [path for path in self._stage_generated_directories(stage_key) if path.exists()]
        if not files and not stage_dirs:
            self.status("Generate that output first")
            return
        stage_label = STAGE_LABELS.get(stage_key, stage_key.title())
        answer = QMessageBox.question(
            self,
            f"Delete {stage_label}",
            f"Delete the generated {stage_label.lower()} output?",
        )
        if answer != QMessageBox.Yes:
            return
        for path in files:
            try:
                path.unlink()
            except OSError as exc:
                QMessageBox.warning(self, "Delete Failed", f"Could not delete:\n{path}\n\n{exc}")
                return
        try:
            self._remove_generated_directories([stage_key])
        except OSError as exc:
            QMessageBox.warning(self, "Delete Failed", f"Could not delete generated folder contents.\n\n{exc}")
            return
        self.clear_derived_path_cache()
        stage_state = self._stage_state(stage_key)
        stage_state["status"] = "waiting"
        stage_state["last_finished_at"] = utc_now_iso()
        self._append_history("deleted", stage_key)
        self.save_active_project()
        self.refresh_derived_paths()
        self.status(f"Deleted {stage_label.lower()} output")

    def delete_all_outputs(self) -> None:
        if not self.active_project_slug:
            self.status("Create or select a project first")
            return
        files = [path for path in self._all_generated_output_files() if path.exists()]
        stage_dirs = [path for stage_key, _label in STAGE_DEFINITIONS for path in self._stage_generated_directories(stage_key) if path.exists()]
        if not files and not stage_dirs:
            self.status("No generated outputs to delete")
            return
        answer = QMessageBox.question(
            self,
            "Clear Generated Files",
            "Delete all generated output files for the current project directory?\n\nThe project file and saved settings will be kept.",
        )
        if answer != QMessageBox.Yes:
            return
        for path in files:
            try:
                path.unlink()
            except OSError as exc:
                QMessageBox.warning(self, "Delete Failed", f"Could not delete:\n{path}\n\n{exc}")
                return
        try:
            self._remove_generated_directories([stage_key for stage_key, _label in STAGE_DEFINITIONS])
        except OSError as exc:
            QMessageBox.warning(self, "Delete Failed", f"Could not delete generated folder contents.\n\n{exc}")
            return
        self.clear_derived_path_cache()
        deleted_stages: list[str] = []
        for stage_key, _label in STAGE_DEFINITIONS:
            stage_files = self._stage_output_files(stage_key)
            if any(path in files for path in stage_files) or any(path in stage_dirs for path in self._stage_generated_directories(stage_key)):
                stage_state = self._stage_state(stage_key)
                stage_state["status"] = "waiting"
                stage_state["last_finished_at"] = utc_now_iso()
                deleted_stages.append(stage_key)
        for stage_key in deleted_stages:
            self._append_history("deleted", stage_key)
        self.save_active_project()
        self.refresh_derived_paths()
        self.status("Cleared generated files")

    def on_proc_step_started(self, args: list[str], cmd: str) -> None:
        stage_key = self._pending_stage_keys.pop(0) if self._pending_stage_keys else self._detect_stage_key(args)
        self._current_stage_key = stage_key
        self._run_cancelled = False
        self._reset_live_stage_progress(stage_key, f"Starting {STAGE_LABELS.get(stage_key, stage_key.title())}" if stage_key else "")
        self._sync_live_progress_bar()
        if not stage_key:
            self.refresh_derived_paths()
            return
        stage_state = self._stage_state(stage_key)
        stage_state["status"] = "running"
        stage_state.pop("blocked_by", None)
        stage_state["command"] = cmd
        stage_state["last_started_at"] = utc_now_iso()
        self.project_run_state["last_run_at"] = stage_state["last_started_at"]
        self._append_history("started", stage_key)
        self.save_active_project()
        self.refresh_derived_paths()

    def on_proc_step_finished(self, args: list[str], exit_code: int, _exit_status) -> None:
        stage_key = self._current_stage_key or self._detect_stage_key(args)
        self._current_stage_key = ""
        if not stage_key:
            self.refresh_derived_paths()
            return
        if self._run_cancelled:
            self.refresh_derived_paths()
            return
        if self._live_run_completed_stages < self._live_run_total_stages:
            self._live_run_completed_stages += 1
        self._reset_live_stage_progress()
        self._sync_live_progress_bar()
        stage_state = self._stage_state(stage_key)
        finished_at = utc_now_iso()
        stage_state["last_finished_at"] = finished_at
        stage_state["exit_code"] = int(exit_code)
        if int(exit_code) == 0:
            stage_state["status"] = "success"
            stage_state["last_success_at"] = finished_at
            if stage_key == "beam":
                legacy_adf = self._stage_saved_snapshot("adf")
                if legacy_adf:
                    self._stage_state("adf").setdefault("snapshot", legacy_adf)
            stage_state["snapshot"] = self._current_stage_snapshot(stage_key)
            self.project_run_state["last_success_at"] = finished_at
            self._append_history("succeeded", stage_key)
            if self._desk_run_project == self.active_project_slug:
                self._desk_completed_steps.add(stage_key)
        else:
            stage_state["status"] = "failed"
            self._append_history("failed", stage_key, exit_code=int(exit_code))
        self.save_active_project()
        self.refresh_derived_paths()

    def on_proc_batch_aborted(self, failed_args: list[str], exit_code: int, skipped_commands: list[list[str]]) -> None:
        failed_stage = self._detect_stage_key(failed_args)
        finished_at = utc_now_iso()
        skipped_keys: list[str] = []
        for command in skipped_commands:
            stage_key = self._detect_stage_key(command)
            if not stage_key:
                continue
            skipped_keys.append(stage_key)
            stage_state = self._stage_state(stage_key)
            stage_state["status"] = "blocked"
            stage_state["blocked_by"] = failed_stage
            stage_state["last_finished_at"] = finished_at
            self._append_history("blocked", stage_key, blocked_by=failed_stage, exit_code=int(exit_code))
        self._pending_stage_keys = []
        self._current_stage_key = ""
        if skipped_keys:
            labels = ", ".join(STAGE_LABELS.get(key, key.title()) for key in skipped_keys)
            self.status(f"Pipeline stopped after {STAGE_LABELS.get(failed_stage, failed_stage.title())} failed; blocked: {labels}")
        self.save_active_project()
        self.refresh_derived_paths()

    def on_proc_started(self, cmd: str):
        self._line_count = 0
        self._started_ts = time.time()
        if not hasattr(self, "_tick"):
            self._tick = QTimer(self)
            self._tick.timeout.connect(self._update_run_info)
        self._tick.start(250)
        self._update_run_info()

    def on_proc_finished(self):
        if hasattr(self, "_tick"):
            self._tick.stop()
        if self.proc.queue:
            self.run_info.setText("Advancing to next stage...")
            return
        self._clear_live_run_progress()
        self.run_info.setText("Idle")
        self.refresh_derived_paths()

    def _update_run_info(self):
        if not (self._current_stage_key or self.proc.running_cmd or self.proc.queue):
            return
        elapsed = int(time.time() - getattr(self, "_started_ts", time.time()))
        mm, ss = divmod(elapsed, 60)
        hh, mm = divmod(mm, 60)
        text = f"Running {self._running_stage_label()} | {hh:02d}:{mm:02d}:{ss:02d}"
        if self._live_stage_progress_total > 0:
            text = (
                f"Running {self._running_stage_label()} | "
                f"{self._live_stage_progress_current}/{self._live_stage_progress_total} | "
                f"{hh:02d}:{mm:02d}:{ss:02d}"
            )
        self.run_info.setText(text)

    def run_beam(self):
        if not self._run_preflight_passes(["beam"], "Workbook Preflight"):
            return
        args = build_beam_command(
            python_executable=which_python(), script_path=SCRIPT_BEAM,
            ffs_paths=self.selected_ffs(), context=self._build_run_context(), include_adf=False,
        )
        self._save_project_if_dirty()
        self._enqueue_stage("beam", args)

    def run_adf(self):
        if self._run_preflight_passes(["adf"], "ADF Preflight"):
            self._enqueue_stage_run_sequence(["adf"])

    def run_compliance(self):
        if not self._run_preflight_passes(["compliance"], "Compliance Preflight"):
            return
        context = self._build_run_context()
        args = build_compliance_command(
            python_executable=which_python(),
            script_path=SCRIPT_COMPLIANCE,
            ffs_paths=self.selected_ffs(),
            context=context,
        )
        self._save_project_if_dirty()
        self._enqueue_stage("compliance", args)

    def build_extract_args(self) -> list[str] | None:
        if not self.active_project_slug:
            return None
        settings = self.current_preset_settings()
        if not settings.shared_frequency_window_valid:
            return None
        ffs = [path for path in self.selected_ffs() if Path(path).exists()]
        s2p = self.selected_s2p()
        if s2p and not Path(s2p).exists():
            s2p = ""
        if not ffs and not s2p:
            return None
        args = [which_python(), "-u", SCRIPT_EXTRACT, str(self.deduced_extract_output())]
        args += ffs
        args += [
            "--smooth", str(settings.smooth),
            "--theta-window", str(settings.theta)
        ]
        if ffs:
            args += ["--beam-workbook", str(self.deduced_beam_output()), "--ffs-cache-dir", str(self._ffs_cache_dir)]
        if s2p:
            args += ["--touchstone", s2p]
        if ffs:
            append_shared_frequency_window(args, settings, prefix="ffs-")
            append_boresight_options(args, self._build_run_context(settings))
        if s2p:
            append_shared_frequency_window(args, settings, prefix="touchstone-")
        return args

    def run_extract(self):
        if not self._run_preflight_passes(["extract"], "Extract Preflight"):
            return
        args = self.build_extract_args()
        if not args:
            self.status("Add a valid .ffs or Touchstone input and fix the shared frequency window if needed")
            return
        self._save_project_if_dirty()
        self._enqueue_stage("extract", args)

    def run_datasheet(self):
        if not self._run_preflight_passes(["datasheet"], "Datasheet Preflight"):
            return
        template_path = self.selected_datasheet_template_path()
        extract_output = self.deduced_extract_output()
        try:
            technical_data_workbook = self.prepare_technical_data_workbook()
        except GoogleSheetDownloadError as exc:
            self.log(str(exc), color="#ff8a80")
            self.status(str(exc))
            return
        settings = self.current_preset_settings()
        context = self._build_run_context(settings=settings)
        args = build_datasheet_command(
            python_executable=which_python(),
            script_path=SCRIPT_DATASHEET,
            output_path=self.deduced_datasheet_output(),
            template_path=template_path,
            extract_workbook=extract_output,
            technical_data_workbook=technical_data_workbook,
            technical_data_sheet=self._technical_data_sheet_name(),
            project_name=self.active_project_name,
            settings=settings,
            metadata_author=self.selected_pdf_metadata_author(),
            radiation_frequencies_ghz=self.radiation_frequencies_arg(),
            context=context,
        )
        self._save_project_if_dirty()
        self._enqueue_stage("datasheet", args)

    def run_plot(self):
        if not self._run_preflight_passes(["plot"], "Plots Preflight"):
            return
        context = self._build_run_context()
        args = build_plot_command(
            python_executable=which_python(),
            script_path=SCRIPT_PLOT,
            context=context,
        )
        self._save_project_if_dirty()
        self._enqueue_stage("plot", args)

    def run_vswr(self):
        if not self._run_preflight_passes(["vswr"], "VSWR Preflight"):
            return
        context = self._build_run_context(touchstone_path=self.selected_s2p())
        args = build_vswr_command(
            python_executable=which_python(),
            script_path=SCRIPT_VSWR,
            context=context,
        )
        self._save_project_if_dirty()
        self._enqueue_stage("vswr", args)

    def run_full(self):
        if not self._run_preflight_passes(FULL_PIPELINE_STAGE_KEYS, "Full Pipeline Preflight"):
            return
        self._show_run_start_feedback("Preparing full pipeline...")
        context = self._build_run_context()
        ffs = self.selected_ffs()
        template_path = self.selected_datasheet_template_path()
        try:
            technical_data_workbook = self.prepare_technical_data_workbook()
        except GoogleSheetDownloadError as exc:
            self._clear_run_start_feedback_if_idle()
            self.log(str(exc), color="#ff8a80")
            self.status(str(exc))
            return

        args_beam = build_beam_command(
            python_executable=which_python(), script_path=SCRIPT_BEAM,
            ffs_paths=ffs, context=context, include_adf=False,
        )
        stage_commands: list[tuple[str, list[str]]] = [("beam", args_beam)]

        stage_commands.append(
            (
                "compliance",
                build_compliance_command(
                    python_executable=which_python(),
                    script_path=SCRIPT_COMPLIANCE,
                    ffs_paths=ffs,
                    context=context,
                ),
            )
        )

        args_extract = self.build_extract_args()
        if args_extract:
            stage_commands.append(("extract", args_extract))

        settings = self.current_preset_settings()
        context = self._build_run_context(settings=settings)
        args_plot = build_plot_command(
            python_executable=which_python(),
            script_path=SCRIPT_PLOT,
            context=context,
        )
        stage_commands.append(("plot", args_plot))

        args_vswr = build_vswr_command(
            python_executable=which_python(),
            script_path=SCRIPT_VSWR,
            context=context,
        )
        stage_commands.append(("vswr", args_vswr))
        if args_extract:
            datasheet_args = build_datasheet_command(
                python_executable=which_python(),
                script_path=SCRIPT_DATASHEET,
                template_path=template_path,
                technical_data_workbook=technical_data_workbook,
                technical_data_sheet=self._technical_data_sheet_name(),
                project_name=self.active_project_name,
                metadata_author=self.selected_pdf_metadata_author(),
                radiation_frequencies_ghz=self.radiation_frequencies_arg(),
                context=context,
            )
            stage_commands.append(("datasheet", datasheet_args))
        stage_commands.append(("adf", build_adf_command(
            python_executable=which_python(), script_path=SCRIPT_ADF, ffs_paths=ffs, context=context,
        )))
        self._save_project_if_dirty()
        self._enqueue_stage_batch(stage_commands)
