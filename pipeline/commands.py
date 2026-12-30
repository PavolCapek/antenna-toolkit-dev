from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from pipeline.run_context import RunContext
from pipeline.settings import PresetSettings
from pipeline.stages import adf_relative_path


def append_boresight_options(args: list[str], context: RunContext | None) -> None:
    if context is not None and context.align_boresight:
        settings = context.settings
        args.extend(["--align-boresight", str(settings.shared_fmin), str(settings.shared_fmax)])


def build_beam_command(
    *,
    python_executable: str,
    script_path: str,
    ffs_paths: Sequence[str | Path],
    output_path: str | Path | None = None,
    settings: PresetSettings | None = None,
    port_labels_json: str = "",
    context: RunContext | None = None,
    include_adf: bool = True,
) -> list[str]:
    if context is not None:
        output_path = context.beam_output
        port_labels_json = context.polar_port_labels_json
        settings = context.settings
    if output_path is None:
        raise ValueError("build_beam_command requires output_path")
    args = [python_executable, "-u", script_path, str(output_path), *(str(path) for path in ffs_paths)]
    if settings is not None:
        args.extend(["--smooth", str(settings.smooth), "--theta-window", str(settings.theta)])
    if not include_adf:
        args.append("--skip-adf")
    else:
        if settings is not None:
            _append_adf_options(args, settings)
        _append_if_text(args, "--port-labels-json", port_labels_json)
    append_boresight_options(args, context)
    if context is not None and context.ffs_cache_dir is not None:
        args.extend(["--ffs-cache-dir", str(context.ffs_cache_dir)])
    return args


def build_adf_command(
    *, python_executable: str, script_path: str, ffs_paths: Sequence[str | Path], context: RunContext,
) -> list[str]:
    output = context.project_dir / adf_relative_path(context.beam_output.stem)
    args = [python_executable, "-u", script_path, str(output), *(str(path) for path in ffs_paths)]
    _append_adf_options(args, context.settings)
    append_boresight_options(args, context)
    _append_if_text(args, "--port-labels-json", context.polar_port_labels_json)
    if context.ffs_cache_dir is not None:
        args.extend(["--ffs-cache-dir", str(context.ffs_cache_dir)])
    return args


def build_compliance_command(
    *,
    python_executable: str,
    script_path: str,
    ffs_paths: Sequence[str | Path],
    output_path: str | Path | None = None,
    settings: PresetSettings | None = None,
    port_labels_json: str = "",
    context: RunContext | None = None,
) -> list[str]:
    if context is not None:
        output_path = context.compliance_output
        port_labels_json = context.polar_port_labels_json
        settings = context.settings
    if output_path is None:
        raise ValueError("build_compliance_command requires output_path")
    args = [python_executable, "-u", script_path, str(output_path), *(str(path) for path in ffs_paths)]
    _append_if_text(args, "--port-labels-json", port_labels_json)
    if settings is not None:
        _append_if_nonzero(args, "--fmin", settings.compliance_fmin)
        _append_if_nonzero(args, "--fmax", settings.compliance_fmax)
        _append_if_text(args, "--omit-angle-range", settings.compliance_omit_angle_range)
        _append_if_nonzero(args, "--sector-width", settings.compliance_sector_width)
        _append_if_nonzero(args, "--sector-center", settings.compliance_sector_center)
    append_boresight_options(args, context)
    if context is not None and context.ffs_cache_dir is not None:
        args.extend(["--ffs-cache-dir", str(context.ffs_cache_dir)])
    return args


def _append_adf_options(args: list[str], settings: PresetSettings) -> None:
    _append_if_text(args, "--adf-manufacturer", settings.adf_manufacturer)
    _append_if_text(args, "--adf-model", settings.adf_model)
    _append_if_nonzero(args, "--adf-fmin", settings.compliance_fmin)
    _append_if_nonzero(args, "--adf-fmax", settings.compliance_fmax)


def _append_if_text(args: list[str], option: str, value: str) -> None:
    text = str(value or "").strip()
    if text:
        args.extend([option, text])


def _append_if_nonzero(args: list[str], option: str, value: float) -> None:
    if float(value) != 0.0:
        args.extend([option, f"{value}"])


def append_shared_frequency_window(args: list[str], settings: PresetSettings, *, prefix: str = "") -> None:
    if not settings.shared_frequency_window_valid:
        raise ValueError("Set a valid shared frequency window or clear it.")
    _append_if_nonzero(args, f"--{prefix}fmin", settings.shared_fmin)
    _append_if_nonzero(args, f"--{prefix}fmax", settings.shared_fmax)


def _radiation_frequencies_arg(value: str | Sequence[float] | None) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return ",".join(f"{frequency}" for frequency in value)


def build_datasheet_command(
    *,
    python_executable: str,
    script_path: str,
    output_path: str | Path | None = None,
    template_path: str | Path | None = None,
    extract_workbook: str | Path | None = None,
    technical_data_workbook: str | Path | None = None,
    technical_data_sheet: str | None = None,
    project_name: str | None = None,
    settings: PresetSettings | None = None,
    metadata_author: str | None = None,
    radiation_frequencies_ghz: str | Sequence[float] | None = None,
    context: RunContext | None = None,
) -> list[str]:
    if context is not None:
        output_path = context.datasheet_output
        extract_workbook = context.extract_output
        settings = context.settings
    if settings is not None:
        if template_path is None:
            template_path = settings.datasheet_template
        if metadata_author is None:
            metadata_author = settings.pdf_metadata_author
    if output_path is None or template_path is None or extract_workbook is None or settings is None:
        raise ValueError("build_datasheet_command requires output_path, template_path, extract_workbook, and settings")
    args = [
        python_executable,
        "-u",
        script_path,
        str(output_path),
        "--template",
        str(template_path),
        "--extract-workbook",
        str(extract_workbook),
    ]
    if technical_data_workbook:
        args.extend(["--technical-data-workbook", str(technical_data_workbook)])
        _append_if_text(args, "--technical-data-sheet", technical_data_sheet or "")
    else:
        _append_if_text(args, "--project-name", project_name or "")
    _append_if_text(args, "--metadata-author", metadata_author or "")
    args.extend(
        [
            "--cartesian-figure-width",
            str(settings.cartesian_figure_width),
            "--cartesian-figure-height",
            str(settings.cartesian_figure_height),
            "--polar-figure-size",
            str(settings.polar_figure_size),
        ]
    )
    if radiation_frequencies_ghz is not None:
        args.extend(["--radiation-frequencies-ghz", _radiation_frequencies_arg(radiation_frequencies_ghz)])
    return args


def build_plot_command(
    *,
    python_executable: str,
    script_path: str,
    input_workbook: str | Path | None = None,
    out_dir: str | Path | None = None,
    settings: PresetSettings | None = None,
    polar_port_labels_json: str = "",
    context: RunContext | None = None,
    reuse_unchanged: bool = False,
) -> list[str]:
    if context is not None:
        input_workbook = context.beam_output
        out_dir = context.project_dir
        settings = context.settings
        polar_port_labels_json = context.polar_port_labels_json
    if input_workbook is None or out_dir is None or settings is None:
        raise ValueError("build_plot_command requires input_workbook, out_dir, and settings")
    args = [
        python_executable,
        "-u",
        script_path,
        str(input_workbook),
        "--out-dir",
        str(out_dir),
        "--grid-color",
        settings.grid_color,
        "--cartesian-grid-line-width",
        str(settings.cartesian_grid_line_width),
        "--polar-grid-line-width",
        str(settings.polar_grid_line_width),
        "--line-colors",
        ",".join([settings.plot_line_1, settings.plot_line_2]),
        "--beamwidth-db-colors",
        ",".join([settings.beamwidth_3db_color, settings.beamwidth_6db_color, settings.beamwidth_10db_color]),
        "--polar-line-colors",
        ",".join(
            [
                settings.polar_azimuth_line_1_color,
                settings.polar_azimuth_line_2_color,
                settings.polar_elevation_line_1_color,
                settings.polar_elevation_line_2_color,
            ]
        ),
        "--polar-line-styles",
        ",".join(
            [
                settings.polar_azimuth_line_1_style,
                settings.polar_azimuth_line_2_style,
                settings.polar_elevation_line_1_style,
                settings.polar_elevation_line_2_style,
            ]
        ),
        "--polar-port-labels-json",
        polar_port_labels_json,
        "--cartesian-line-width",
        str(settings.cartesian_line_width),
        "--cartesian-figure-width",
        str(settings.cartesian_figure_width),
        "--cartesian-figure-height",
        str(settings.cartesian_figure_height),
        "--polar-figure-size",
        str(settings.polar_figure_size),
        "--polar-line-width",
        str(settings.polar_line_width),
        "--cartesian-font-size",
        str(settings.cartesian_font_size),
        "--polar-font-size",
        str(settings.polar_font_size),
        "--cartesian-legend-font-size",
        str(settings.cartesian_legend_font_size),
        "--polar-legend-font-size",
        str(settings.polar_legend_font_size),
        "--rings",
        settings.rings,
        "--angle-step",
        str(settings.angle),
        "--clip-db",
        str(settings.clip),
        "--smooth-window",
        str(settings.smooth2),
        "--x-step",
        str(settings.shared_xstep),
    ]
    _append_if_text(args, "--gain-legend-labels", settings.gain_legend_labels)
    _append_if_text(args, "--beamwidth-legend-labels", settings.beamwidth_legend_labels)
    _append_if_text(args, "--beam-eff-legend-labels", settings.beam_eff_legend_labels)
    _append_if_nonzero(args, "--gain-ymin", settings.gain_ymin)
    _append_if_nonzero(args, "--gain-ymax", settings.gain_ymax)
    _append_if_nonzero(args, "--gain-y-step", settings.gain_y_step)
    _append_if_nonzero(args, "--beamwidth-ymin", settings.beamwidth_ymin)
    _append_if_nonzero(args, "--beamwidth-ymax", settings.beamwidth_ymax)
    _append_if_nonzero(args, "--beamwidth-y-step", settings.beamwidth_y_step)
    _append_if_nonzero(args, "--beam-eff-ymin", settings.beam_eff_ymin)
    _append_if_nonzero(args, "--beam-eff-ymax", settings.beam_eff_ymax)
    _append_if_nonzero(args, "--beam-eff-y-step", settings.beam_eff_y_step)
    if settings.shared_xlog:
        args.append("--x-log")
    if reuse_unchanged:
        args.append("--reuse-unchanged")
    append_shared_frequency_window(args, settings)
    return args


def build_vswr_command(
    *,
    python_executable: str,
    script_path: str,
    touchstone_path: str | Path | None = None,
    output_path: str | Path | None = None,
    settings: PresetSettings | None = None,
    context: RunContext | None = None,
) -> list[str]:
    if context is not None:
        touchstone_path = context.touchstone_path
        output_path = context.vswr_output
        settings = context.settings
    if touchstone_path is None or output_path is None or settings is None:
        raise ValueError("build_vswr_command requires touchstone_path, output_path, and settings")
    args = [
        python_executable,
        "-u",
        script_path,
        str(touchstone_path),
        "--output",
        str(output_path),
        "--grid-color",
        settings.grid_color,
        "--cartesian-grid-line-width",
        str(settings.cartesian_grid_line_width),
        "--line-colors",
        ",".join([settings.plot_line_1, settings.plot_line_2]),
        "--cartesian-line-width",
        str(settings.cartesian_line_width),
        "--cartesian-figure-width",
        str(settings.cartesian_figure_width),
        "--cartesian-figure-height",
        str(settings.cartesian_figure_height),
        "--cartesian-font-size",
        str(settings.cartesian_font_size),
        "--cartesian-legend-font-size",
        str(settings.cartesian_legend_font_size),
        "--x-step",
        str(settings.shared_xstep),
        "--ymin",
        str(settings.vswr_ymin),
        "--ymax",
        str(settings.vswr_ymax),
        "--y-step",
        str(settings.vswr_ystep),
        "--smooth-window",
        str(settings.vswr_smooth),
    ]
    _append_if_text(args, "--legend-labels", settings.vswr_legend_labels)
    if settings.shared_xlog:
        args.append("--x-log")
    append_shared_frequency_window(args, settings)
    return args
