from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

import plot
from datasheet.artifacts import artifact_manifest_path, build_asset_record, load_artifact_manifest, update_artifact_manifest
from pipeline.stages import plot_manifest_matches_outputs


def test_incremental_plots_reuse_unchanged_families_and_repair_missing_assets(tmp_path, monkeypatch):
    workbook = tmp_path / "sample.xlsx"
    output = tmp_path / "plots"
    with pd.ExcelWriter(workbook, engine="openpyxl") as writer:
        pd.DataFrame({
            "freq_GHz": [5.0, 5.0], "phi_cut_deg": [0, 90], "max_gain_dBi": [12.0, 13.0],
            "beamwidth_6dB_2sided_deg": [16.0, 17.0], "eta_beam_percent": [50.0, 51.0],
        }).to_excel(writer, sheet_name="Sample_H", index=False)
        pd.DataFrame({"theta_deg": [-180, 0, 180], "5.000 GHz": [-20, 0, -20]}).to_excel(
            writer, sheet_name="Sample_H_phi0", index=False,
        )

    rendered = []

    def write_chart(out_path, *, label):
        chart = Path(out_path)
        rendered.append(chart.name)
        chart.parent.mkdir(parents=True, exist_ok=True)
        legend = chart.with_stem(f"{chart.stem}-legend")
        chart.write_text(f"<svg><!-- {label} --></svg>", encoding="utf-8")
        legend.write_text("<svg/>", encoding="utf-8")
        return str(chart), str(legend)

    monkeypatch.setattr(plot, "plot_xy", lambda _x, _series, _names, out, **kw: write_chart(out, label=kw["y_max"]))
    monkeypatch.setattr(plot, "save_polar", lambda out, *_args, **_kw: write_chart(out, label="polar"))

    def run(*options):
        rendered.clear()
        monkeypatch.setattr(sys, "argv", ["plot.py", str(workbook), "--out-dir", str(output), *options])
        plot.main()

    run()
    full_render = set(rendered)
    assert {"sample-gain.svg", "sample-beamwidth.svg", "sample-beam-efficiency.svg"} <= full_render
    assert any("-polar-" in name for name in full_render)

    manifest_path = artifact_manifest_path(output, "sample")
    previous = load_artifact_manifest(manifest_path)
    vswr = build_asset_record(output / "sample-vswr.svg")
    update_artifact_manifest(output, "sample", vswr=vswr)
    gain = output / "sample-gain.svg"
    gain_legend = output / "sample-gain-legend.svg"
    untouched = {file: file.stat().st_mtime_ns for file in output.rglob("*.svg") if file not in {gain, gain_legend}}

    run("--reuse-unchanged", "--gain-ymax", "35")
    assert rendered == ["sample-gain.svg"]
    assert "35.0" in gain.read_text(encoding="utf-8")
    assert {file: file.stat().st_mtime_ns for file in untouched} == untouched
    updated = load_artifact_manifest(manifest_path)
    assert updated["charts"] == {**previous["charts"], "vswr": vswr}
    assert plot_manifest_matches_outputs(output, "sample", list(output.rglob("*.svg")))

    run("--reuse-unchanged", "--gain-ymax", "35")
    assert rendered == []

    polar_legend = next((output / "polar_single").rglob("*-legend.svg"))
    polar_legend.unlink()
    gain.write_text("edited", encoding="utf-8")
    run("--reuse-unchanged", "--gain-ymax", "35")
    assert set(rendered) == {"sample-gain.svg"} | {name for name in full_render if "-polar-" in name}
    assert polar_legend.is_file()
    assert "35.0" in gain.read_text(encoding="utf-8")

    run("--gain-ymax", "35")
    assert set(rendered) == full_render

    run("--reuse-unchanged", "--gain-ymax", "35", "--grid-color", "#abcdef")
    assert set(rendered) == full_render
