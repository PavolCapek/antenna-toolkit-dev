from __future__ import annotations

import hashlib
import json
from argparse import Namespace
from functools import partial
from pathlib import Path

from datasheet.artifacts import artifact_manifest_path, load_artifact_manifest, rebase_artifact_paths, save_artifact_manifest
from pipeline.atomic import StageWorkspace
from pipeline.versions import PLOT_ASSET_STYLE_VERSION


PLOT_FAMILIES = {
    "gain": ("gain",),
    "beamwidth": ("beamwidth",),
    "beamwidth_planes": ("beamwidth_planes",),
    "beam_efficiency": ("beam_efficiency",),
    "polar": ("polar_combined", "polar_combined_planes", "polar_single", "polar_planes"),
}
POLAR_DIRECTORIES = ("polar_combined", "polar_single")
PLOT_REUSE_VERSION = 1

_CARTESIAN_OPTIONS = {
    "cartesian_grid_line_width", "cartesian_line_width", "cartesian_figure_width", "cartesian_figure_height",
    "cartesian_font_size", "cartesian_legend_font_size", "x_step", "x_log",
}
_POLAR_OPTIONS = {
    "polar_grid_line_width", "polar_line_width", "polar_figure_size", "polar_font_size", "polar_legend_font_size",
    "polar_line_colors", "polar_line_styles", "polar_port_labels_json", "rings", "angle_step", "clip_db",
}
_BEAMWIDTH_RANGE = {"beamwidth_ymin", "beamwidth_ymax", "beamwidth_y_step"}
_FAMILY_OPTIONS = {
    "gain": _CARTESIAN_OPTIONS | {"gain_ymin", "gain_ymax", "gain_y_step", "gain_legend_labels"},
    "beamwidth": _CARTESIAN_OPTIONS | _BEAMWIDTH_RANGE | {"beamwidth_legend_labels"},
    "beamwidth_planes": _CARTESIAN_OPTIONS | _BEAMWIDTH_RANGE | {"beamwidth_db_colors"},
    "beam_efficiency": _CARTESIAN_OPTIONS | {"beam_eff_ymin", "beam_eff_ymax", "beam_eff_y_step", "beam_eff_legend_labels"},
    "polar": _POLAR_OPTIONS,
}


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(partial(handle.read, 256 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def plot_signatures(args: Namespace, workbook_digest: str, renderer_versions: tuple[str, ...]) -> dict[str, str]:
    options = vars(args)
    if options.get("smooth_window") == 1:
        options = {**options, "preserve_svg_samples": True}
    specific = set().union(*_FAMILY_OPTIONS.values())
    # Treat new options as shared until their effect on the chart families is known.
    shared = options.keys() - specific - {"input_xlsx", "out_dir", "reuse_unchanged"}
    return {
        family: _digest((
            PLOT_REUSE_VERSION, PLOT_ASSET_STYLE_VERSION, renderer_versions, workbook_digest,
            {key: options[key] for key in shared | keys},
        ))
        for family, keys in _FAMILY_OPTIONS.items()
    }


def _family_assets(charts: dict, family: str, root: Path) -> tuple[str, set[Path]]:
    records = {}
    assets = set()
    for key in PLOT_FAMILIES[family]:
        value = charts[key]
        records[key] = []
        if value is None:
            continue
        for record in value if isinstance(value, list) else (value,):
            normalized = dict(record)
            for name in ("svg", "legend_svg"):
                if name == "legend_svg" and name not in record:
                    continue
                asset = Path(record[name]).resolve()
                relative = asset.relative_to(root)
                if asset.suffix != ".svg" or not asset.stat().st_size:
                    raise ValueError(f"Invalid SVG output: {asset}")
                assets.add(relative)
                normalized[name] = (relative.as_posix(), file_digest(asset))
            records[key].append(normalized)
    return _digest(records), assets


def reusable_families(manifest: dict, signatures: dict[str, str], root: Path) -> dict[str, set[Path]]:
    saved = manifest.get("plot_reuse")
    if not isinstance(saved, dict):
        return {}
    reusable = {}
    for family, signature in signatures.items():
        previous = saved.get(family)
        if not isinstance(previous, dict) or previous.get("inputs") != signature:
            continue
        try:
            digest, assets = _family_assets(manifest["charts"], family, root)
        except (KeyError, OSError, TypeError, ValueError):
            continue
        if digest == previous.get("outputs"):
            reusable[family] = assets
    return reusable


def publish_plots(
    stage: StageWorkspace,
    bookstem: str,
    charts: dict,
    signatures: dict[str, str],
    reused: dict[str, set[Path]],
) -> None:
    """Publish regenerated chart families while holding the artifact lock."""
    root = stage.final_root
    manifest_path = artifact_manifest_path(root, bookstem)
    manifest = load_artifact_manifest(manifest_path, bookstem=bookstem)
    if reused and reusable_families(manifest, {family: signatures[family] for family in reused}, root) != reused:
        raise SystemExit("The plot files changed during generation. Run Plots again.")

    kept = set().union(*reused.values())
    staged = set()
    saved = {}
    published_charts = rebase_artifact_paths(charts, stage.root, root)
    for family, keys in PLOT_FAMILIES.items():
        if family in reused:
            saved[family] = manifest["plot_reuse"][family]
            continue
        digest, paths = _family_assets(charts, family, stage.root)
        staged.update(paths)
        manifest["charts"].update({key: published_charts[key] for key in keys})
        if family in signatures:
            saved[family] = {"inputs": signatures[family], "outputs": digest}

    if not staged and not kept:
        raise SystemExit("No workbook samples overlap the requested frequency window; existing plots were preserved.")
    manifest["plot_reuse"] = saved
    manifest_name = manifest_path.name
    save_artifact_manifest(stage.path(manifest_name), manifest)

    # Polar variants are published together, so directory replacement also removes their obsolete frequencies.
    kept_names = {path.parts[0] for path in kept}
    staged_names = {path.parts[0] for path in staged}
    current_names = kept_names | staged_names
    obsolete = {
        path.name
        for pattern in ("gain*", "beamwidth*", "beam-efficiency*", "polar*")
        for path in root.glob(f"{bookstem}-{pattern}.svg")
        if path.name not in current_names
    }
    obsolete.update(name for name in POLAR_DIRECTORIES if name not in current_names and (root / name).exists())
    stage.publish([*sorted(staged_names), manifest_name], obsolete=sorted(obsolete), validate=sorted(staged))
