from __future__ import annotations

import unittest
from pathlib import Path

import pytest

from pipeline.commands import build_beam_command, build_compliance_command, build_datasheet_command, build_plot_command, build_vswr_command
from pipeline.run_context import RunContext
from pipeline.settings import PresetSettings


class PipelineCommandTests(unittest.TestCase):
    @pytest.mark.export_acceptance
    def test_plot_smoothing_defaults_off_and_respects_saved_windows(self) -> None:
        for values, expected in [({}, ("1", "1")), ({"smooth2": 5, "vswr_smooth": 7}, ("5", "7"))]:
            with self.subTest(values=values):
                settings = PresetSettings.from_mapping(values)
                plot = build_plot_command(
                    python_executable="python", script_path="plot.py", input_workbook="beam.xlsx",
                    out_dir="out", settings=settings,
                )
                vswr = build_vswr_command(
                    python_executable="python", script_path="plot_vswr.py", touchstone_path="source.s1p",
                    output_path="vswr.svg", settings=settings,
                )
                windows = tuple(args[args.index("--smooth-window") + 1] for args in (plot, vswr))
                self.assertEqual(windows, expected)

    def test_plot_and_vswr_commands_use_each_shared_frequency_bound(self) -> None:
        for lower, upper in ((0, 0), (5.0, 0), (0, 6.0), (5.0, 6.0)):
            with self.subTest(lower=lower, upper=upper):
                settings = PresetSettings(shared_fmin=lower, shared_fmax=upper)
                plot = build_plot_command(
                    python_executable="python", script_path="plot.py", input_workbook="beam.xlsx",
                    out_dir="out", settings=settings,
                )
                vswr = build_vswr_command(
                    python_executable="python", script_path="plot_vswr.py", touchstone_path="source.s1p",
                    output_path="vswr.svg", settings=settings,
                )
                for args in (plot, vswr):
                    for option, value in (("--fmin", lower), ("--fmax", upper)):
                        if value:
                            self.assertEqual(args[args.index(option) + 1], str(value))
                        else:
                            self.assertNotIn(option, args)

    def test_preset_settings_normalize_legacy_plot_keys(self) -> None:
        settings = PresetSettings.from_mapping(
            {
                "plot_line_width": 3.5,
                "plot_grid_line_width": 1.25,
                "plot_font_size": 12,
                "plot_legend_font_size": 9,
                "plot_line_1": "#abcdef",
                "plot_line_2": "#123456",
            }
        )

        self.assertEqual(settings.cartesian_line_width, 3.5)
        self.assertEqual(settings.polar_line_width, 3.5)
        self.assertEqual(settings.cartesian_grid_line_width, 1.25)
        self.assertEqual(settings.polar_grid_line_width, 1.25)
        self.assertEqual(settings.cartesian_font_size, 12.0)
        self.assertEqual(settings.polar_font_size, 12.0)
        self.assertEqual(settings.cartesian_legend_font_size, 9.0)
        self.assertEqual(settings.polar_legend_font_size, 9.0)
        self.assertEqual(settings.polar_azimuth_line_1_color, "#abcdef")
        self.assertEqual(settings.polar_elevation_line_2_color, "#123456")

    @pytest.mark.export_acceptance
    def test_datasheet_command_uses_typed_settings(self) -> None:
        settings = PresetSettings(
            cartesian_figure_width=9.25,
            cartesian_figure_height=3.75,
            polar_figure_size=7.5,
            pdf_metadata_author="Jane Engineer",
        )

        command = build_datasheet_command(
            python_executable="python",
            script_path="datasheet_pdf.py",
            output_path="out.pdf",
            template_path="template.pdf",
            extract_workbook="extract.xlsx",
            technical_data_workbook="technical-data.xlsx",
            technical_data_sheet="Datasheet",
            settings=settings,
            radiation_frequencies_ghz="2.4,5.8",
        )

        self.assertEqual(command[:4], ["python", "-u", "datasheet_pdf.py", "out.pdf"])
        self.assertEqual(command[command.index("--template") + 1], "template.pdf")
        self.assertEqual(command[command.index("--extract-workbook") + 1], "extract.xlsx")
        self.assertEqual(command[command.index("--technical-data-workbook") + 1], "technical-data.xlsx")
        self.assertEqual(command[command.index("--metadata-author") + 1], "Jane Engineer")
        self.assertNotIn("--datasheet-type", command)
        self.assertNotIn("--datasheet-layout", command)
        self.assertNotIn("--datasheet-asset-ids", command)
        self.assertEqual(command[command.index("--technical-data-sheet") + 1], "Datasheet")
        self.assertNotIn("--technical-data-product-id", command)
        self.assertEqual(command[command.index("--cartesian-figure-width") + 1], "9.25")
        self.assertEqual(command[command.index("--cartesian-figure-height") + 1], "3.75")
        self.assertEqual(command[command.index("--polar-figure-size") + 1], "7.5")
        self.assertEqual(command[command.index("--radiation-frequencies-ghz") + 1], "2.4,5.8")

    @pytest.mark.export_acceptance
    def test_datasheet_command_omits_optional_radiation_frequencies(self) -> None:
        command = build_datasheet_command(
            python_executable="python",
            script_path="datasheet_pdf.py",
            output_path="out.pdf",
            template_path="template.pdf",
            extract_workbook="extract.xlsx",
            technical_data_workbook="technical-data.xlsx",
            settings=PresetSettings(),
        )

        self.assertNotIn("--radiation-frequencies-ghz", command)
        self.assertNotIn("--datasheet-type", command)
        self.assertNotIn("--datasheet-layout", command)
        self.assertNotIn("--datasheet-asset-ids", command)
        self.assertNotIn("--technical-data-sheet", command)
        self.assertNotIn("--technical-data-product-id", command)

    @pytest.mark.export_acceptance
    def test_datasheet_command_preserves_explicit_empty_radiation_selection(self) -> None:
        command = build_datasheet_command(
            python_executable="python", script_path="datasheet_pdf.py", output_path="out.pdf",
            template_path="template.pdf", extract_workbook="extract.xlsx",
            settings=PresetSettings(), radiation_frequencies_ghz=[],
        )
        self.assertEqual(command[-2:], ["--radiation-frequencies-ghz", ""])

    @pytest.mark.export_acceptance
    def test_plot_command_uses_typed_settings(self) -> None:
        settings = PresetSettings(
            plot_line_1="#111111",
            plot_line_2="#222222",
            beamwidth_3db_color="#333333",
            beamwidth_6db_color="#444444",
            beamwidth_10db_color="#555555",
            polar_azimuth_line_1_color="#666666",
            polar_azimuth_line_2_color="#777777",
            polar_elevation_line_1_color="#888888",
            polar_elevation_line_2_color="#999999",
            polar_azimuth_line_1_style="dashed",
            polar_azimuth_line_2_style="solid",
            polar_elevation_line_1_style="solid",
            polar_elevation_line_2_style="dashed",
            cartesian_figure_width=9.25,
            cartesian_figure_height=3.75,
            polar_figure_size=7.5,
            shared_fmin=0.3,
            shared_fmax=3.0,
            shared_xlog=True,
            gain_legend_labels="Gain A",
        )

        command = build_plot_command(
            python_executable="python",
            script_path="plot.py",
            input_workbook="input.xlsx",
            out_dir="out",
            settings=settings,
            polar_port_labels_json='{"file.ffs":"H"}',
        )

        self.assertEqual(command[command.index("--cartesian-figure-width") + 1], "9.25")
        self.assertEqual(command[command.index("--cartesian-figure-height") + 1], "3.75")
        self.assertEqual(command[command.index("--polar-figure-size") + 1], "7.5")
        self.assertEqual(command[command.index("--polar-line-colors") + 1], "#666666,#777777,#888888,#999999")
        self.assertEqual(command[command.index("--polar-line-styles") + 1], "dashed,solid,solid,dashed")
        self.assertEqual(command[command.index("--beamwidth-db-colors") + 1], "#333333,#444444,#555555")
        self.assertEqual(command[command.index("--polar-port-labels-json") + 1], '{"file.ffs":"H"}')
        self.assertIn("--x-log", command)
        self.assertEqual(command[command.index("--fmin") + 1], "0.3")
        self.assertEqual(command[command.index("--gain-legend-labels") + 1], "Gain A")

    @pytest.mark.export_acceptance
    def test_vswr_command_uses_typed_settings(self) -> None:
        settings = PresetSettings(
            plot_line_1="#111111",
            plot_line_2="#222222",
            cartesian_figure_width=9.25,
            cartesian_figure_height=3.75,
            vswr_ymin=1.0,
            vswr_ymax=4.0,
            vswr_ystep=0.5,
            vswr_smooth=7,
            vswr_legend_labels="Port 1",
        )

        command = build_vswr_command(
            python_executable="python",
            script_path="plot_vswr.py",
            touchstone_path="input.s1p",
            output_path="out.svg",
            settings=settings,
        )

        self.assertEqual(command[command.index("--cartesian-figure-width") + 1], "9.25")
        self.assertEqual(command[command.index("--cartesian-figure-height") + 1], "3.75")
        self.assertEqual(command[command.index("--line-colors") + 1], "#111111,#222222")
        self.assertEqual(command[command.index("--ymax") + 1], "4.0")
        self.assertEqual(command[command.index("--smooth-window") + 1], "7")
        self.assertEqual(command[command.index("--legend-labels") + 1], "Port 1")

    def test_commands_accept_run_context(self) -> None:
        settings = PresetSettings(
            plot_line_1="#101010",
            plot_line_2="#202020",
            compliance_fmin=4.9,
            compliance_fmax=6.1,
            compliance_omit_angle_range="178-180",
            compliance_sector_width=90.0,
            compliance_sector_center=5.5,
        )
        context = RunContext(
            project_slug="demo",
            project_dir=Path("project"),
            beam_output=Path("project/demo.xlsx"),
            extract_output=Path("project/demo-extracted-data.xlsx"),
            datasheet_output=Path("project/demo-datasheet.pdf"),
            vswr_output=Path("project/demo-vswr.svg"),
            settings=settings,
            compliance_output=Path("project/demo-compliance.xlsx"),
            polar_port_labels_json='{"one.ffs":"P1"}',
            touchstone_path="Input data/demo.s2p",
        )

        plot_command = build_plot_command(
            python_executable="python",
            script_path="plot.py",
            context=context,
        )
        self.assertIn(str(context.beam_output), plot_command)
        self.assertIn("project", plot_command)
        self.assertEqual(plot_command[plot_command.index("--polar-port-labels-json") + 1], '{"one.ffs":"P1"}')

        beam_command = build_beam_command(
            python_executable="python", script_path="beamwidth_xlsx.py",
            ffs_paths=["one.ffs"], context=context,
        )
        self.assertIn(str(context.beam_output), beam_command)
        self.assertEqual(beam_command[beam_command.index("--port-labels-json") + 1], '{"one.ffs":"P1"}')
        self.assertEqual(beam_command[beam_command.index("--adf-fmin") + 1], "4.9")
        self.assertEqual(beam_command[beam_command.index("--adf-fmax") + 1], "6.1")

        vswr_command = build_vswr_command(
            python_executable="python",
            script_path="plot_vswr.py",
            context=context,
        )
        self.assertIn("Input data/demo.s2p", vswr_command)
        self.assertIn(str(context.vswr_output), vswr_command)

        datasheet_command = build_datasheet_command(
            python_executable="python",
            script_path="datasheet_pdf.py",
            template_path="template.pdf",
            technical_data_workbook="technical-data.xlsx",
            context=context,
            radiation_frequencies_ghz=[2.4, 5.8],
        )
        self.assertIn(str(context.datasheet_output), datasheet_command)
        self.assertIn(str(context.extract_output), datasheet_command)
        self.assertEqual(datasheet_command[datasheet_command.index("--radiation-frequencies-ghz") + 1], "2.4,5.8")
        self.assertNotIn("--datasheet-type", datasheet_command)
        self.assertNotIn("--datasheet-layout", datasheet_command)
        self.assertNotIn("--datasheet-asset-ids", datasheet_command)

        compliance_command = build_compliance_command(
            python_executable="python",
            script_path="compliance_report.py",
            ffs_paths=["one.ffs", "two.ffs"],
            context=context,
        )
        self.assertIn(str(context.compliance_output), compliance_command)
        self.assertIn("one.ffs", compliance_command)
        self.assertIn("--port-labels-json", compliance_command)
        self.assertEqual(
            compliance_command[compliance_command.index("--omit-angle-range") + 1],
            "178-180",
        )
        self.assertEqual(compliance_command[compliance_command.index("--fmin") + 1], "4.9")
        self.assertEqual(compliance_command[compliance_command.index("--fmax") + 1], "6.1")
        self.assertEqual(compliance_command[compliance_command.index("--sector-width") + 1], "90.0")
        self.assertEqual(compliance_command[compliance_command.index("--sector-center") + 1], "5.5")


if __name__ == "__main__":
    unittest.main()
