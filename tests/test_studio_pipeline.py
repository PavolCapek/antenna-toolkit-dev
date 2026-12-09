from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import pytest

from datasheet.artifacts import build_asset_record, load_artifact_manifest, update_artifact_manifest
from pipeline.stages import (
    plot_manifest_matches_outputs,
    stage_generated_directories,
    stage_is_applicable,
    stage_output_files,
    stage_settings_snapshot,
    stage_stale_detail,
    stage_tool_versions,
)


class StudioPipelineTests(unittest.TestCase):
    def test_beam_outputs_include_adf_envelopes_and_export_version(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project_dir = Path(temp)
            adf = project_dir / "radiaiton pattern files" / "adf" / "Demo.adf"
            files = stage_output_files(
                "beam", project_dir=project_dir, beam_output=project_dir / "Demo.xlsx",
                extract_output=project_dir / "extract.xlsx", datasheet_output=project_dir / "datasheet.pdf",
                vswr_output=project_dir / "vswr.svg",
            )
            self.assertIn(adf, files)
            self.assertFalse(adf.exists())  # Missing ADF must keep Workbook ready to rerun.
            self.assertEqual(files.count(adf), 1)
        self.assertIn("adf_export", stage_tool_versions("beam"))

    @pytest.mark.export_acceptance
    def test_stage_settings_snapshot_filters_by_stage(self) -> None:
        values = {
            "smooth": 5,
            "theta": 8,
            "grid_color": "#aaaaaa",
            "polar_figure_size": 7.5,
            "polar_line_width": 3,
            "vswr_ymax": 4,
            "adf_manufacturer": "Maker",
            "adf_model": "Example",
            "compliance_fmin": 4.9,
            "compliance_fmax": 6.1,
            "compliance_omit_angle_range": "180-180",
            "compliance_sector_width": 90.0,
            "compliance_sector_center": 6.0,
            "unrelated": "ignored",
        }

        self.assertEqual(stage_settings_snapshot("beam", values), {
            "smooth": 5, "theta": 8,
        })
        self.assertEqual(stage_settings_snapshot("adf", values), {
            "adf_manufacturer": "Maker", "adf_model": "Example", "compliance_fmin": 4.9, "compliance_fmax": 6.1,
        })
        self.assertIn("grid_color", stage_settings_snapshot("plot", values))
        self.assertIn("polar_figure_size", stage_settings_snapshot("plot", values))
        self.assertIn("polar_figure_size", stage_settings_snapshot("datasheet", values))
        self.assertNotIn("unrelated", stage_settings_snapshot("plot", values))
        self.assertIn("vswr_ymax", stage_settings_snapshot("vswr", values))
        self.assertEqual(
            stage_settings_snapshot("compliance", values),
            {
                "compliance_fmin": 4.9,
                "compliance_fmax": 6.1,
                "compliance_omit_angle_range": "180-180",
                "compliance_sector_width": 90.0,
                "compliance_sector_center": 6.0,
            },
        )

    def test_stage_output_files_include_generated_plot_assets_and_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project_dir = Path(temp)
            beam_output = project_dir / "Demo.xlsx"
            polar_file = project_dir / "polar_combined" / "x.svg"
            polar_file.parent.mkdir()
            polar_file.write_text("svg", encoding="utf-8")
            plane_file = project_dir / "Demo-beamwidth-e-plane-h.svg"
            plane_file.write_text("svg", encoding="utf-8")

            files = stage_output_files(
                "plot",
                project_dir=project_dir,
                beam_output=beam_output,
                extract_output=project_dir / "extract.xlsx",
                datasheet_output=project_dir / "datasheet.pdf",
                vswr_output=project_dir / "vswr.svg",
            )

        names = {path.name for path in files}
        self.assertIn("Demo-gain.svg", names)
        self.assertIn("Demo-artifacts.json", names)
        self.assertIn("Demo-beamwidth-e-plane-h.svg", names)
        self.assertIn("x.svg", names)

    def test_plot_manifest_validates_recorded_assets_and_leaves_vswr_to_its_own_stage(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            polar = root / "polar_single" / "polar.svg"
            legend = polar.with_stem("polar-legend")
            polar.parent.mkdir()
            polar.touch()
            legend.touch()
            manifest = update_artifact_manifest(
                root, "Demo",
                polar_single=[build_asset_record(polar, legend_path=legend)],
                vswr=build_asset_record(root / "absent-vswr.svg"),
            )

            self.assertTrue(plot_manifest_matches_outputs(root, "Demo", [polar, legend]))
            self.assertFalse(plot_manifest_matches_outputs(root, "Demo", [legend]))
            self.assertFalse(plot_manifest_matches_outputs(root, "Demo", [polar]))
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            payload["charts"]["polar_single"] = 42
            manifest.write_text(json.dumps(payload), encoding="utf-8")
            self.assertFalse(plot_manifest_matches_outputs(root, "Demo", [polar, legend]))
            update_artifact_manifest(root, "Demo", polar_single=[build_asset_record(polar, legend_path=legend)])
            self.assertTrue(plot_manifest_matches_outputs(root, "Demo", [polar, legend]))
            self.assertEqual(load_artifact_manifest(manifest)["charts"]["vswr"], payload["charts"]["vswr"])

            manifest.write_text("invalid JSON", encoding="utf-8")
            self.assertFalse(plot_manifest_matches_outputs(root, "Demo", [polar, legend]))

    def test_one_sided_settings_invalidate_only_older_affected_stage_snapshots(self) -> None:
        for stage in ("extract", "plot", "vswr", "datasheet"):
            for lower, upper in ((4.8, 0), (0, 6.0), (0, 0), (4.8, 6.0)):
                with self.subTest(stage=stage, lower=lower, upper=upper):
                    settings = {"shared_fmin": lower, "shared_fmax": upper}
                    snapshot = stage_settings_snapshot(stage, settings)
                    self.assertEqual(snapshot.get("single_frequency_bound_applied", False), bool(lower) != bool(upper))
                    self.assertEqual(stage_settings_snapshot("beam", settings), {})

    def test_stage_generated_directories_and_applicability(self) -> None:
        project_dir = Path("project")

        self.assertEqual(
            stage_generated_directories("beam", project_dir=project_dir),
            [
                project_dir / "radiaiton pattern files",
                project_dir / "ant_files",
                project_dir / "linkCalc",
                project_dir / "netsim",
            ],
        )
        self.assertEqual(
            stage_generated_directories("plot", project_dir=project_dir),
            [project_dir / "polar_combined", project_dir / "polar_single"],
        )
        self.assertTrue(stage_is_applicable("datasheet", has_enabled_ffs=True, has_touchstone=True))
        self.assertFalse(stage_is_applicable("datasheet", has_enabled_ffs=True, has_touchstone=False))
        self.assertTrue(stage_is_applicable("vswr", has_enabled_ffs=False, has_touchstone=True))
        self.assertTrue(stage_is_applicable("compliance", has_enabled_ffs=True, has_touchstone=False))

    def test_compliance_stage_has_output_and_version(self) -> None:
        project_dir = Path("project")
        compliance_output = project_dir / "demo-compliance.xlsx"
        files = stage_output_files(
            "compliance",
            project_dir=project_dir,
            beam_output=project_dir / "demo.xlsx",
            extract_output=project_dir / "extract.xlsx",
            datasheet_output=project_dir / "datasheet.pdf",
            vswr_output=project_dir / "vswr.svg",
            compliance_output=compliance_output,
        )

        self.assertEqual(
            files,
            [compliance_output, project_dir / "demo-compliance-evidence.pdf"],
        )
        self.assertEqual(stage_tool_versions("compliance")["compliance_rules"], 8)

    def test_stage_tool_versions_and_stale_detail(self) -> None:
        versions = stage_tool_versions("datasheet", plot_asset_style_version=3, datasheet_render_version=2)

        self.assertEqual(versions["plot_assets"], 3)
        self.assertEqual(versions["datasheet_render"], 2)
        self.assertIn("beam_data", versions)
        self.assertIn("extract_data", versions)
        self.assertIn("touchstone_parser", versions)
        self.assertIn("vswr_assets", versions)
        self.assertEqual(stage_stale_detail("plot", {"plot_assets": 2}, {"plot_assets": 3}), "App plot styling changed. Rerun Plots only.")
        self.assertEqual(stage_stale_detail("plot", {"plot_assets": 3}, {"plot_assets": 3}), "")


if __name__ == "__main__":
    unittest.main()
