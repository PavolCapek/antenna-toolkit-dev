from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from importlib.metadata import version
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import fitz
import pandas as pd
import pytest

from datasheet.artifacts import build_asset_record, load_artifact_manifest, update_artifact_manifest
from datasheet.models import DatasheetTableRow
from datasheet.tables import (
    extra_rows_for_sections,
    is_electrical_section,
    resolve_datasheet_tables,
    row_for_fixed_label,
)
from datasheet_pdf import (
    ChartReplacement,
    _build_chart_replacements,
    _build_netqui_1pol_placeholder_chart_replacements,
    _build_netqui_1pol_selected_chart_replacements,
    _build_rfe_selected_chart_replacements,
    _cartesian_svg_rect,
    _collect_chart_slots,
    _find_combined_polar_series_assets,
    _find_combined_polar_triplet_assets,
    _find_selected_combined_polar_assets,
    _legend_target_rect,
    _layout_split_chart_rects,
    _find_beamwidth_plane_asset,
    _manifest_slot_asset,
    _normalize_plot_widths,
    _place_chart_replacements_on_page,
    _polar_svg_rect,
    _redraw_chart_headings,
    _redraw_template_table_separators,
    _separate_plot_and_legend_rects,
    _shared_side_legend_scale,
    _svg_to_pdf_bytes,
    _extract_page_spans,
    _replace_exact_span_text,
    _replace_header_placeholders,
    _replace_chart_images,
    _reflow_chart_replacements,
    _shift_chart_replacement,
    _update_footer_dates,
    build_datasheet_pdf,
    build_replacements_from_workbook,
    load_technical_data_workbook,
    main as datasheet_main,
)
from datasheet.templates import (
    NETQUI_1POL_PLACEHOLDER_TEMPLATE_ADAPTER,
    NETQUI_1POL_TEMPLATE_ADAPTER,
    NETQUI_TEMPLATE_ADAPTER,
    RFE_TEMPLATE_ADAPTER,
    TemplateChartSlot,
    resolve_template_adapter,
)


REPO_ROOT = Path(__file__).resolve().parent.parent
MYRIAD_REGULAR = REPO_ROOT / "Fonts" / "Myriad Pro" / "MYRIADPRO-REGULAR.OTF"
BASELINE_DIR = Path(__file__).resolve().parent / "fixtures" / "datasheet_pages"


FIELD_ROWS = [
    ("Frequency Range", "4900 - 7125 MHz"),
    ("Gain", "16.0 dBi"),
    ("Azimuth Beam Width -3 dB/-6dB", "H 42\N{DEGREE SIGN}, V 42\N{DEGREE SIGN} / H 63\N{DEGREE SIGN}, V 63\N{DEGREE SIGN}"),
    ("Elevation Beam Width -3 dB/-6dB", "H 16\N{DEGREE SIGN}, V 17\N{DEGREE SIGN} / H 26\N{DEGREE SIGN}, V 25\N{DEGREE SIGN}"),
    ("Beam Efficiency", "96 %*"),
    ("Front-to-Back Ratio", "27 dB"),
    ("VSWR", "<1.8"),
    ("Impedance", "50 Ohm"),
]


class DatasheetPdfTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.template_pdf = self.root / "template.pdf"
        self.extract_workbook = self.root / "extract.xlsx"
        self.technical_workbook = self.root / "technical.xlsx"
        self.output_pdf = self.root / "output.pdf"
        self.gain_svg = self.root / "extract-gain.svg"
        self.gain_legend_svg = self.root / "extract-gain-legend.svg"
        self.vswr_svg = self.root / "extract-vswr.svg"
        self.vswr_legend_svg = self.root / "extract-vswr-legend.svg"
        self.beamwidth_svg = self.root / "extract-beamwidth.svg"
        self.beamwidth_legend_svg = self.root / "extract-beamwidth-legend.svg"
        self.beamwidth_e_plane_h_svg = self.root / "extract-beamwidth-e-plane-h.svg"
        self.beamwidth_e_plane_h_legend_svg = self.root / "extract-beamwidth-e-plane-h-legend.svg"
        self.beamwidth_h_plane_h_svg = self.root / "extract-beamwidth-h-plane-h.svg"
        self.beamwidth_h_plane_h_legend_svg = self.root / "extract-beamwidth-h-plane-h-legend.svg"
        self.manifest_gain_svg = self.root / "manifest-gain.svg"
        self.manifest_gain_legend_svg = self.root / "manifest-gain-legend.svg"
        self.manifest_beamwidth_svg = self.root / "manifest-beamwidth.svg"
        self.manifest_beamwidth_legend_svg = self.root / "manifest-beamwidth-legend.svg"
        self.manifest_azimuth_svg = self.root / "manifest-azimuth.svg"
        self.manifest_azimuth_legend_svg = self.root / "manifest-azimuth-legend.svg"
        self.manifest_elevation_svg = self.root / "manifest-elevation.svg"
        self.manifest_elevation_legend_svg = self.root / "manifest-elevation-legend.svg"
        self.polar_azimuth_dir = self.root / "polar_single" / "azimuth"
        self.polar_elevation_dir = self.root / "polar_single" / "elevation"
        self.azimuth_svg = self.polar_azimuth_dir / "extract-polar-azimuth-5.500-GHz.svg"
        self.azimuth_legend_svg = self.polar_azimuth_dir / "extract-polar-azimuth-5.500-GHz-legend.svg"
        self.elevation_svg = self.polar_elevation_dir / "extract-polar-elevation-5.500-GHz.svg"
        self.elevation_legend_svg = self.polar_elevation_dir / "extract-polar-elevation-5.500-GHz-legend.svg"
        self.polar_combined_dir = self.root / "polar_combined"
        self.combined_low_svg = self.polar_combined_dir / "extract-polar-4.900-GHz-combined.svg"
        self.combined_low_legend_svg = self.polar_combined_dir / "extract-polar-4.900-GHz-combined-legend.svg"
        self.combined_mid_svg = self.polar_combined_dir / "extract-polar-6.000-GHz-combined.svg"
        self.combined_mid_legend_svg = self.polar_combined_dir / "extract-polar-6.000-GHz-combined-legend.svg"
        self.combined_high_svg = self.polar_combined_dir / "extract-polar-7.125-GHz-combined.svg"
        self.combined_high_legend_svg = self.polar_combined_dir / "extract-polar-7.125-GHz-combined-legend.svg"
        self.polar_combined_eh_dir = self.polar_combined_dir / "e-h-plane"
        self.combined_eh_low_svg = self.polar_combined_eh_dir / "extract-polar-4.900-GHz-e-h-plane-combined.svg"
        self.combined_eh_low_legend_svg = self.polar_combined_eh_dir / "extract-polar-4.900-GHz-e-h-plane-combined-legend.svg"
        self.combined_eh_mid_svg = self.polar_combined_eh_dir / "extract-polar-6.000-GHz-e-h-plane-combined.svg"
        self.combined_eh_mid_legend_svg = self.polar_combined_eh_dir / "extract-polar-6.000-GHz-e-h-plane-combined-legend.svg"
        self.combined_eh_high_svg = self.polar_combined_eh_dir / "extract-polar-7.125-GHz-e-h-plane-combined.svg"
        self.combined_eh_high_legend_svg = self.polar_combined_eh_dir / "extract-polar-7.125-GHz-e-h-plane-combined-legend.svg"
        self.page2_gain_rect = fitz.Rect(24.0, 120.0, 324.0, 240.0)
        self.page2_beamwidth_rect = fitz.Rect(24.0, 280.0, 324.0, 400.0)
        self.page2_azimuth_rect = fitz.Rect(24.0, 460.0, 164.0, 600.0)
        self.page2_elevation_rect = fitz.Rect(204.0, 460.0, 344.0, 600.0)
        self._write_svg(self.gain_svg, "#00ff00", width=300, height=120)
        self._write_svg(self.gain_legend_svg, "#ffffff", width=140, height=70)
        self._write_svg(self.vswr_svg, "#ff8800", width=300, height=120)
        self._write_svg(self.vswr_legend_svg, "#ffffff", width=90, height=70)
        self._write_svg(self.beamwidth_svg, "#ffff00", width=300, height=120)
        self._write_svg(self.beamwidth_legend_svg, "#ffffff", width=180, height=110)
        self._write_svg(self.beamwidth_e_plane_h_svg, "#990000", width=300, height=120)
        self._write_svg(self.beamwidth_e_plane_h_legend_svg, "#ffffff", width=90, height=130)
        self._write_svg(self.beamwidth_h_plane_h_svg, "#111111", width=300, height=120)
        self._write_svg(self.beamwidth_h_plane_h_legend_svg, "#ffffff", width=90, height=130)
        self._write_svg(self.manifest_gain_svg, "#228833", width=300, height=120)
        self._write_svg(self.manifest_gain_legend_svg, "#ffffff", width=140, height=70)
        self._write_svg(self.manifest_beamwidth_svg, "#ddcc33", width=300, height=120)
        self._write_svg(self.manifest_beamwidth_legend_svg, "#ffffff", width=180, height=110)
        self._write_svg(self.manifest_azimuth_svg, "#0099cc", width=140, height=140)
        self._write_svg(self.manifest_azimuth_legend_svg, "#ffffff", width=150, height=70)
        self._write_svg(self.manifest_elevation_svg, "#cc33aa", width=140, height=140)
        self._write_svg(self.manifest_elevation_legend_svg, "#ffffff", width=150, height=70)
        self._write_svg(self.azimuth_svg, "#00ffff", width=140, height=140)
        self._write_svg(self.azimuth_legend_svg, "#ffffff", width=150, height=70)
        self._write_svg(self.elevation_svg, "#ff00ff", width=140, height=140)
        self._write_svg(self.elevation_legend_svg, "#ffffff", width=150, height=70)
        self._write_svg(self.combined_low_svg, "#11aaee", width=140, height=140)
        self._write_svg(self.combined_low_legend_svg, "#ffffff", width=150, height=70)
        self._write_svg(self.combined_mid_svg, "#22bb88", width=140, height=140)
        self._write_svg(self.combined_mid_legend_svg, "#ffffff", width=150, height=70)
        self._write_svg(self.combined_high_svg, "#aa44dd", width=140, height=140)
        self._write_svg(self.combined_high_legend_svg, "#ffffff", width=150, height=70)
        self._write_svg(self.combined_eh_low_svg, "#1188ee", width=140, height=140)
        self._write_svg(self.combined_eh_low_legend_svg, "#ffffff", width=150, height=70)
        self._write_svg(self.combined_eh_mid_svg, "#228866", width=140, height=140)
        self._write_svg(self.combined_eh_mid_legend_svg, "#ffffff", width=150, height=70)
        self._write_svg(self.combined_eh_high_svg, "#8844dd", width=140, height=140)
        self._write_svg(self.combined_eh_high_legend_svg, "#ffffff", width=150, height=70)
        self._write_template_pdf()
        self._write_extract_workbook()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _write_template_pdf(
        self,
        value_fontname: str = "helv",
        value_fontfile: str | None = None,
        reverse_polar_slot_order: bool = False,
        add_legend_handles: bool = False,
        add_technical_data: bool = False,
        omit_first_technical_value_separator: bool = False,
        metadata: dict[str, str] | None = None,
        xml_metadata: str | None = None,
        field_rows: list[tuple[str, str]] | None = None,
        technical_rows: list[tuple[str, str]] | None = None,
        technical_row_steps: list[float] | None = None,
    ) -> None:
        with fitz.open() as doc:
            page = doc.new_page()
            if add_technical_data:
                page.insert_text((34.0, 48.0), "Product Datasheet", fontsize=12, fontname="helv", color=(0.14, 0.12, 0.12))
                page.insert_text((34.0, 66.0), "Product ID:", fontsize=8, fontname="helv", color=(0.14, 0.12, 0.12))
                page.insert_text((80.0, 66.0), "PRODUCT_ID_PLACEHOLDER", fontsize=7, fontname="helv", color=(0.14, 0.12, 0.12))
                page.insert_text((34.0, 96.0), "ANTENNA NAME", fontsize=18, fontname="helv", color=(0.14, 0.12, 0.12))
                page.insert_text((36.0, 158.0), "TECHNICAL DATA", fontsize=8, fontname="helv", color=(0.14, 0.12, 0.12))
                tech_rows = technical_rows or [
                    ("Radio Connection", "Template connector"),
                    ("Antenna Type", "Template type"),
                    ("Materials", "Template material"),
                    ("Enviromental", "Template IP"),
                ]
                tech_y = 174.0
                for index, (label, value) in enumerate(tech_rows):
                    row_step = technical_row_steps[index] if technical_row_steps and index < len(technical_row_steps) else 12.0
                    page.insert_text((38.0, tech_y), label, fontsize=7, fontname="helv", color=(0.14, 0.12, 0.12))
                    page.insert_text((140.0, tech_y), value, fontsize=7, fontname="helv", color=(0.25, 0.25, 0.25))
                    if omit_first_technical_value_separator and index == 0:
                        page.draw_line((36.638, tech_y + row_step - 6.0), (138.0, tech_y + row_step - 6.0), color=(0.14, 0.12, 0.12), width=0.25)
                    else:
                        page.draw_line((36.638, tech_y + row_step - 6.0), (299.0, tech_y + row_step - 6.0), color=(0.14, 0.12, 0.12), width=0.25)
                    tech_y += row_step
                page.insert_text((36.0, 300.0), "PERFORMANCE", fontsize=8, fontname="helv", color=(0.14, 0.12, 0.12))
                y = 316.0
            else:
                y = 72.0
            for label, value in field_rows or FIELD_ROWS:
                page.insert_text((38.0, y), label, fontsize=7, fontname="helv", color=(0.14, 0.12, 0.12))
                kwargs = {
                    "fontsize": 7,
                    "fontname": value_fontname,
                    "color": (0.25, 0.25, 0.25),
                }
                if value_fontfile:
                    kwargs["fontfile"] = value_fontfile
                page.insert_text((260.0, y), value, **kwargs)
                y += 18.0
            if add_technical_data:
                page.insert_text((36.0, 780.0), "1/2 ANTENNA NAME Rev 09-2025", fontsize=7, fontname="helv", color=(0.14, 0.12, 0.12))
            charts_page = doc.new_page()
            red_pix = self._svg_pixmap("#ff0000", 300, 120)
            blue_pix = self._svg_pixmap("#0000ff", 300, 120)
            cyan_pix = self._svg_pixmap("#00ffff", 140, 140)
            magenta_pix = self._svg_pixmap("#ff00ff", 140, 140)
            charts_page.insert_image(self.page2_gain_rect, pixmap=red_pix, keep_proportion=True)
            charts_page.insert_image(self.page2_beamwidth_rect, pixmap=blue_pix, keep_proportion=True)
            polar_slots = [
                (self.page2_azimuth_rect, cyan_pix),
                (fitz.Rect(self.page2_elevation_rect), magenta_pix),
            ]
            if reverse_polar_slot_order:
                adjusted_elevation_rect = fitz.Rect(self.page2_elevation_rect)
                adjusted_elevation_rect.y0 -= 1.0
                adjusted_elevation_rect.y1 -= 1.0
                polar_slots = [
                    (adjusted_elevation_rect, magenta_pix),
                    (self.page2_azimuth_rect, cyan_pix),
                ]
            for rect, pixmap in polar_slots:
                charts_page.insert_image(rect, pixmap=pixmap, keep_proportion=True)
            charts_page.insert_text((360.0, 180.0), "Gain H (IEEE)", fontsize=7, fontname="helv")
            charts_page.insert_text((360.0, 196.0), "Gain V (IEEE)", fontsize=7, fontname="helv")
            charts_page.insert_text((360.0, 338.0), "Beamwidth Azimuth H -6 dB", fontsize=7, fontname="helv")
            charts_page.insert_text((360.0, 354.0), "Beamwidth Azimuth V -6 dB", fontsize=7, fontname="helv")
            charts_page.insert_text((360.0, 370.0), "Beamwidth Elevation H -6 dB", fontsize=7, fontname="helv")
            charts_page.insert_text((360.0, 386.0), "Beamwidth Elevation V -6 dB", fontsize=7, fontname="helv")
            charts_page.insert_text((self.page2_azimuth_rect.x0, self.page2_azimuth_rect.y0 - 18.0), "AZIMUTH PATTERN", fontsize=8, fontname="helv", color=(0.9, 0.0, 0.0))
            charts_page.insert_text((self.page2_elevation_rect.x0, self.page2_elevation_rect.y0 - 18.0), "ELEVATION PATTERN", fontsize=8, fontname="helv", color=(0.9, 0.0, 0.0))
            charts_page.insert_text((28.0, 616.0), "H - Port Pattern Azimuth 5.5 GHz", fontsize=7, fontname="helv")
            charts_page.insert_text((28.0, 632.0), "V - Port Pattern Azimuth 5.5 GHz", fontsize=7, fontname="helv")
            charts_page.insert_text((208.0, 616.0), "H - Port Pattern Elevation 5.5 GHz", fontsize=7, fontname="helv")
            charts_page.insert_text((208.0, 632.0), "V - Port Pattern Elevation 5.5 GHz", fontsize=7, fontname="helv")
            if add_technical_data:
                charts_page.insert_text((36.0, 780.0), "2/2 ANTENNA NAME Rev 09-2025", fontsize=7, fontname="helv", color=(0.14, 0.12, 0.12))
            if add_legend_handles:
                charts_page.draw_line((337.0, 172.0), (353.0, 172.0), color=(0.17, 0.71, 0.96), width=2.0)
                charts_page.draw_line((337.0, 330.0), (353.0, 330.0), color=(0.17, 0.71, 0.96), width=2.0)
                charts_page.draw_line((95.0, 608.0), (111.0, 608.0), color=(0.17, 0.71, 0.96), width=2.0)
            if metadata is not None:
                doc.set_metadata(metadata)
            if xml_metadata is not None and hasattr(doc, "set_xml_metadata"):
                doc.set_xml_metadata(xml_metadata)
            doc.save(self.template_pdf)

    def _write_netqui_chart_template_pdf(self) -> tuple[fitz.Rect, fitz.Rect, fitz.Rect, fitz.Rect]:
        with fitz.open() as doc:
            doc.new_page()
            page = doc.new_page(width=596.0, height=842.0)
            red_pix = self._svg_pixmap("#ff0000", 300, 120)
            gray_pix = self._svg_pixmap("#808080", 300, 120)
            black_pix = self._svg_pixmap("#000000", 300, 120)
            polar_pix = self._svg_pixmap("#00ffff", 140, 140)
            gain_rect = fitz.Rect(42.75, 51.50, 263.25, 218.00)
            vswr_rect = fitz.Rect(266.25, 50.75, 486.75, 218.00)
            e_plane_rect = fitz.Rect(42.75, 278.94, 293.25, 449.19)
            h_plane_rect = fitz.Rect(296.25, 278.94, 549.00, 449.19)
            polar_rects = [
                fitz.Rect(42.75, 498.15, 209.25, 648.90),
                fitz.Rect(212.25, 496.65, 378.00, 648.90),
                fitz.Rect(381.00, 495.90, 543.75, 648.90),
            ]
            for rect, pixmap in [
                (gain_rect, red_pix),
                (vswr_rect, gray_pix),
                (e_plane_rect, black_pix),
                (h_plane_rect, black_pix),
                *[(rect, polar_pix) for rect in polar_rects],
            ]:
                page.insert_image(rect, pixmap=pixmap, keep_proportion=True)
            page.insert_text((36.0, 32.0), "ANTENNA GAIN", fontsize=8, fontname="helv")
            page.insert_text((360.0, 32.0), "VSWR", fontsize=8, fontname="helv")
            page.insert_text((36.0, 260.0), "ANTENNA BEAMWIDTH", fontsize=8, fontname="helv")
            page.insert_text((36.0, 480.0), "RADIATION PATTERNS", fontsize=8, fontname="helv")
            doc.save(self.template_pdf)
        return gain_rect, vswr_rect, e_plane_rect, h_plane_rect

    def _write_netqui_technical_template_pdf(self) -> None:
        with fitz.open() as doc:
            page = doc.new_page(width=596.0, height=842.0)
            page.insert_text((42.8, 45.8), "RUGGED LOG-PERIODIC ANTENNA", fontsize=18.0, fontname="helv", color=(0.14, 0.12, 0.12))
            page.insert_text((42.8, 89.7), "SKU: RLP-F-33-A", fontsize=12.0, fontname="helv", color=(0.14, 0.12, 0.12))
            page.insert_text((41.2, 414.5), "ELECTRICAL DATA", fontsize=10.0, fontname="helv", color=(0.14, 0.12, 0.12))
            page.insert_text((302.2, 414.5), "MECHANICAL DATA", fontsize=10.0, fontname="helv", color=(0.14, 0.12, 0.12))
            left_rows = [
                ("Antenna Type", "Log-periodic Antenna", 439.7),
                ("Frequency Range", "300 - 3000 MHZ", 453.3),
                ("Polarization", "Single linear, Vertical", 467.0),
                ("Gain", "9.5 dBi", 480.6),
                ("Beamwidth E plane.", "55/75/95 deg (-3/-6/-10 dB)", 494.2),
                ("Beamwidth H plane.", "80/100/130 deg (-3/-6/-10 dB)", 507.8),
                ("VSWR", "<1.5", 521.4),
                ("Nominal Impedance", "50 ohm", 535.0),
                ("Max Input Power", "150W", 548.7),
            ]
            for label, value, y in left_rows:
                page.insert_text((41.2, y), label, fontsize=10.0, fontname="helv", color=(0.14, 0.12, 0.12))
                page.insert_text((148.5, y), value, fontsize=10.0, fontname="helv", color=(0.25, 0.25, 0.25))
            right_rows = [
                ("Dimensions (LxWxD)", "1142 x 200 x 618 mm", 439.7),
                ("Weight", "6.7 kg", 453.3),
                ("RF Connection", "N female", 467.0),
                ("Pole Mounting Diameter", "60 - 120 mm", 480.6),
                ("Material", "Aluminium, ABS, ABS+PMMA", 494.2),
                ("Wind Survival", "180 km/h", 521.4),
            ]
            for label, value, y in right_rows:
                page.insert_text((302.2, y), label, fontsize=10.0, fontname="helv", color=(0.14, 0.12, 0.12))
                page.insert_text((433.5, y), value, fontsize=10.0, fontname="helv", color=(0.25, 0.25, 0.25))
            page.insert_text((35.0, 585.0), "DIMMENSIONS", fontsize=10.0, fontname="helv", color=(0.14, 0.12, 0.12))

            charts_page = doc.new_page(width=596.0, height=842.0)
            red_pix = self._svg_pixmap("#ff0000", 300, 120)
            gray_pix = self._svg_pixmap("#808080", 300, 120)
            black_pix = self._svg_pixmap("#000000", 300, 120)
            polar_pix = self._svg_pixmap("#00ffff", 140, 140)
            gain_rect = fitz.Rect(42.75, 51.50, 263.25, 218.00)
            vswr_rect = fitz.Rect(266.25, 50.75, 486.75, 218.00)
            e_plane_rect = fitz.Rect(42.75, 278.94, 293.25, 449.19)
            h_plane_rect = fitz.Rect(296.25, 278.94, 549.00, 449.19)
            polar_rects = [
                fitz.Rect(42.75, 498.15, 209.25, 648.90),
                fitz.Rect(212.25, 496.65, 378.00, 648.90),
                fitz.Rect(381.00, 495.90, 543.75, 648.90),
            ]
            for rect, pixmap in [
                (gain_rect, red_pix),
                (vswr_rect, gray_pix),
                (e_plane_rect, black_pix),
                (h_plane_rect, black_pix),
                *[(rect, polar_pix) for rect in polar_rects],
            ]:
                charts_page.insert_image(rect, pixmap=pixmap, keep_proportion=True)
            charts_page.insert_text((36.0, 32.0), "ANTENNA GAIN", fontsize=8, fontname="helv")
            charts_page.insert_text((360.0, 32.0), "VSWR", fontsize=8, fontname="helv")
            charts_page.insert_text((36.0, 260.0), "ANTENNA BEAMWIDTH", fontsize=8, fontname="helv")
            charts_page.insert_text((36.0, 480.0), "RADIATION PATTERNS", fontsize=8, fontname="helv")
            doc.save(self.template_pdf)

    def _write_svg(self, path: Path, fill: str, width: int, height: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
                f'viewBox="0 0 {width} {height}">'
                f'<rect x="0" y="0" width="{width}" height="{height}" fill="{fill}"/>'
                "</svg>"
            ),
            encoding="utf-8",
        )

    def _svg_pixmap(self, fill: str, width: int, height: int) -> fitz.Pixmap:
        svg_path = self.root / f"tmp_{fill.strip('#')}_{width}x{height}.svg"
        self._write_svg(svg_path, fill, width, height)
        with fitz.open(svg_path) as doc:
            return doc[0].get_pixmap(alpha=False)

    def _pixel_rgb(self, page: fitz.Page, point: fitz.Point) -> tuple[int, int, int]:
        pix = page.get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False)
        width = pix.width
        height = pix.height
        x = max(0, min(width - 1, int(point.x)))
        y = max(0, min(height - 1, int(point.y)))
        offset = (y * width + x) * pix.n
        samples = pix.samples
        return (samples[offset], samples[offset + 1], samples[offset + 2])

    def _count_colored_runs(
        self,
        pix: fitz.Pixmap,
        *,
        y: int,
        rgb_min: tuple[int, int, int],
        rgb_max: tuple[int, int, int],
    ) -> int:
        y = max(0, min(pix.height - 1, y))
        runs = 0
        in_run = False
        for x in range(pix.width):
            offset = (y * pix.width + x) * pix.n
            red = pix.samples[offset]
            green = pix.samples[offset + 1]
            blue = pix.samples[offset + 2]
            is_match = (
                rgb_min[0] <= red <= rgb_max[0]
                and rgb_min[1] <= green <= rgb_max[1]
                and rgb_min[2] <= blue <= rgb_max[2]
            )
            if is_match and not in_run:
                runs += 1
                in_run = True
            elif not is_match:
                in_run = False
        return runs

    def _write_extract_workbook(self) -> None:
        ffs_summary = pd.DataFrame(
            [
                {
                    "source_file": "sample_h.ffs",
                    "polarization": "Horizontal",
                    "points_used": 24,
                    "freq_min_GHz": 4.9,
                    "freq_max_GHz": 7.125,
                    "max_gain_dBi_in_range": 19.4676,
                    "avg_gain_dBi_in_range": 18.4587,
                    "avg_azimuth_bw_3dB_deg": 20.3992,
                    "avg_azimuth_bw_6dB_deg": 30.2033,
                    "avg_elevation_bw_3dB_deg": 20.2844,
                    "avg_elevation_bw_6dB_deg": 28.9986,
                    "avg_beam_efficiency_percent": 98.3847,
                    "avg_front_to_back_dB": 28.2308,
                },
                {
                    "source_file": "sample_v.ffs",
                    "polarization": "Vertical",
                    "points_used": 24,
                    "freq_min_GHz": 4.9,
                    "freq_max_GHz": 7.125,
                    "max_gain_dBi_in_range": 19.4470,
                    "avg_gain_dBi_in_range": 18.4582,
                    "avg_azimuth_bw_3dB_deg": 20.2901,
                    "avg_azimuth_bw_6dB_deg": 29.0035,
                    "avg_elevation_bw_3dB_deg": 20.3714,
                    "avg_elevation_bw_6dB_deg": 30.1488,
                    "avg_beam_efficiency_percent": 98.4032,
                    "avg_front_to_back_dB": 28.2327,
                },
            ]
        )
        touchstone_summary = pd.DataFrame(
            [
                {
                    "touchstone_file": "sample.s2p",
                    "port": "Port 1",
                    "points_used": 576,
                    "freq_min_GHz": 4.9,
                    "freq_max_GHz": 7.125,
                    "max_vswr_in_range": 1.7050,
                    "avg_vswr_in_range": 1.2393,
                    "avg_impedance_real_ohm": 43.9696,
                    "avg_impedance_imag_ohm": -0.4488,
                    "avg_impedance_magnitude_ohm": 44.4315,
                    "reference_impedance_ohm": 50,
                },
                {
                    "touchstone_file": "sample.s2p",
                    "port": "Port 2",
                    "points_used": 576,
                    "freq_min_GHz": 4.9,
                    "freq_max_GHz": 7.125,
                    "max_vswr_in_range": 1.9161,
                    "avg_vswr_in_range": 1.2734,
                    "avg_impedance_real_ohm": 45.4613,
                    "avg_impedance_imag_ohm": -1.2152,
                    "avg_impedance_magnitude_ohm": 46.2532,
                    "reference_impedance_ohm": 50,
                },
            ]
        )
        with pd.ExcelWriter(self.extract_workbook) as writer:
            ffs_summary.to_excel(writer, sheet_name="ffs_summary", index=False)
            touchstone_summary.to_excel(writer, sheet_name="touchstone_summary", index=False)

    def _write_technical_workbook(self, rows: list[tuple[object, object]]) -> None:
        pd.DataFrame(rows).to_excel(self.technical_workbook, sheet_name="Sheet1", index=False, header=False)

    @pytest.mark.export_acceptance
    def test_bundled_templates_match_approved_page_images(self) -> None:
        # Distinct colors make plot slots and frequency ordering visible in the snapshots.
        for plane, folder, colors in (
            ("azimuth", self.polar_azimuth_dir, ("#008c99", "#3355cc")),
            ("elevation", self.polar_elevation_dir, ("#994455", "#aa7711")),
        ):
            for frequency, color in zip((4.9, 6.0), colors):
                self._write_svg(folder / f"extract-polar-{plane}-{frequency:.3f}-GHz.svg", color, 140, 140)
        for frequency, color in ((5.3, "#006677"), (5.7, "#cc9966"), (6.6, "#663344")):
            path = self.polar_combined_eh_dir / f"extract-polar-{frequency:.3f}-GHz-e-h-plane-combined.svg"
            self._write_svg(path, color, 140, 140)
        legend_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="140" height="48" viewBox="0 0 140 48">'
            '<path d="M5 14h26 M5 32h26" stroke="#146a98" stroke-width="2"/>'
            '<path d="M37 14h84 M37 32h68" stroke="#434955" stroke-width="2"/>'
            '</svg>'
        )
        charts = [self.gain_svg, self.vswr_svg, self.beamwidth_svg, self.beamwidth_e_plane_h_svg, self.beamwidth_h_plane_h_svg]
        for folder in (self.polar_azimuth_dir, self.polar_elevation_dir, self.polar_combined_eh_dir):
            charts.extend(path for path in folder.glob("*.svg") if not path.stem.endswith("-legend"))
        for chart in charts:
            chart.with_stem(f"{chart.stem}-legend").write_text(legend_svg, encoding="utf-8")
        rows = [
            ("Section", "Label", "Value"),
            ("Technical Data", "Antenna Name", "Baseline Antenna"),
            ("Technical Data", "Product ID", "BASE-5800"),
            ("Mechanical Data", "Weight", "4.2 kg (including the adjustable mast mounting bracket)"),
            ("Mechanical Data", "RF Connection", "2x N-type female connectors with weatherproof caps"),
        ]
        pd.DataFrame(rows).to_excel(self.technical_workbook, index=False, header=False)
        continuation_workbook = self.root / "technical-continuation.xlsx"
        extra_rows = [("Mechanical Data", f"Option {i:02}", f"Accessory {i:02}") for i in range(1, 13)]
        pd.DataFrame([*rows, *extra_rows]).to_excel(continuation_workbook, index=False, header=False)

        update = os.environ.get("UPDATE_DATASHEET_BASELINES") == "1"
        render_requirements = BASELINE_DIR / "requirements.txt"
        versions = [line.split("==") for line in render_requirements.read_text(encoding="utf-8").splitlines()]
        installed = ", ".join(f"{package}=={version(package)}" for package, _ in versions)
        if update:
            self.assertEqual(installed, ", ".join(f"{package}=={pin}" for package, pin in versions))
        fixed_time = datetime(2025, 6, 15, 12).astimezone()
        for style, name, selected, workbook in (
            ("rfe", "automatic", None, self.technical_workbook),
            ("rfe", "selected", [4.9, 5.5, 6.0], continuation_workbook),
            ("rfe", "empty", [], None),
            ("netqui", "automatic", None, self.technical_workbook),
            ("netqui", "selected", [4.9, 5.3, 6.0], self.technical_workbook),
            ("netqui", "empty", [], None),
        ):
            with self.subTest(style=style, radiation=name):
                template_name = "Datasheet - RFE.pdf" if style == "rfe" else "Datasheet - Netqui - 1Pol.pdf"
                with patch("datasheet_pdf.datetime") as clock:
                    clock.now.return_value = fixed_time
                    build_datasheet_pdf(
                        self.output_pdf,
                        REPO_ROOT / "Templates" / template_name,
                        self.extract_workbook,
                        workbook,
                        project_name="Baseline Antenna",
                        radiation_frequencies_ghz=selected,
                    )
                reference = BASELINE_DIR / style / name
                with fitz.open(self.output_pdf) as doc:
                    if style == "rfe" and name == "selected":
                        self.assertIn("Option 12", doc[1].get_text())
                        self.assertIn("ANTENNA GAIN", doc[2].get_text())
                        self.assertIn("AZIMUTH PATTERN", doc[3].get_text())
                    paths = [reference / f"page-{number:02}.png" for number in range(1, doc.page_count + 1)]
                    if update:
                        reference.mkdir(parents=True, exist_ok=True)
                        for obsolete in set(reference.glob("page-*.png")) - set(paths):
                            obsolete.unlink()
                    else:
                        self.assertEqual(sorted(reference.glob("page-*.png")), paths, "Page count changed")
                    for page, path in zip(doc, paths):
                        actual = page.get_pixmap(alpha=False)
                        if update:
                            actual.save(path)
                        else:
                            expected = fitz.Pixmap(path)
                            self.assertEqual((actual.width, actual.height), (expected.width, expected.height))
                            self.assertTrue(
                                actual.samples == expected.samples,
                                f"{path.relative_to(BASELINE_DIR)}: page image differs. Renderer: {installed}. "
                                f"For an exact comparison install {render_requirements.relative_to(REPO_ROOT)}.",
                            )

    @pytest.mark.export_acceptance
    def test_table_overflow_fails_cli_and_preserves_published_pdf(self) -> None:
        with fitz.open() as previous_pdf:
            previous_pdf.new_page().insert_text((36, 36), "Last successful export")
            published = previous_pdf.tobytes()
        for template_name, section, label, values in (
            ("Datasheet - RFE.pdf", "Mechanical Data", "Audit Attribute", ["Audit value"] * 80),
            ("Datasheet - Netqui - 1Pol.pdf", "Mechanical Data", "Audit Attribute", ["Audit value"] * 80),
            ("Datasheet - RFE.pdf", "Performance", "Audit Attribute", ["Audit value"] * 80),
            ("Datasheet - Netqui - 1Pol.pdf", "Electrical Data", "Audit Attribute", ["Audit value"] * 80),
            ("Datasheet - RFE.pdf", "Mechanical Data", "Accessory", ["Weatherproof bracket " * 50]),
            ("Datasheet - Netqui - 1Pol.pdf", "Mechanical Data", "Accessory", ["W" * 100]),
        ):
            with self.subTest(template=template_name, section=section, rows=len(values)):
                self.output_pdf.write_bytes(published)
                rows = [(section, f"{label} {index:02}", value) for index, value in enumerate(values, 1)]
                pd.DataFrame([("Section", "Label", "Value"), *rows]).to_excel(
                    self.technical_workbook, index=False, header=False,
                )
                args = [
                    "datasheet_pdf.py", str(self.output_pdf),
                    "--template", str(REPO_ROOT / "Templates" / template_name),
                    "--extract-workbook", str(self.extract_workbook),
                    "--technical-data-workbook", str(self.technical_workbook),
                    "--radiation-frequencies-ghz", "",
                ]
                console = StringIO()
                with patch("sys.argv", args), redirect_stdout(console):
                    exit_code = datasheet_main()
                self.assertEqual(exit_code, 1, console.getvalue())
                reported_section = "Technical Data" if "RFE" in template_name and section == "Mechanical Data" else section
                self.assertRegex(console.getvalue(), rf"ERROR: {reported_section} row '{label} \d+'")
                self.assertEqual(self.output_pdf.read_bytes(), published)
                self.assertFalse(list(self.root.glob(".datasheet-staging-*")))

    @pytest.mark.export_acceptance
    def test_rfe_rejects_long_workbook_value_in_fixed_performance_slot(self) -> None:
        self._write_technical_workbook([("Polarization", "W" * 100)])
        with self.assertRaisesRegex(ValueError, "Performance row 'Polarization' does not fit"):
            build_datasheet_pdf(
                self.output_pdf,
                REPO_ROOT / "Templates" / "Datasheet - RFE.pdf",
                self.extract_workbook,
                self.technical_workbook,
                radiation_frequencies_ghz=[],
            )
        self.assertFalse(self.output_pdf.exists())

    @pytest.mark.export_acceptance
    def test_bundled_templates_use_placeholders_without_technical_data(self) -> None:
        for name, examples in (
            ("Datasheet - RFE.pdf", ("TwistPort™ Waveguide Connector", "160 km/h", "312 mm")),
            ("Datasheet - Netqui - 1Pol.pdf", ("150W", "1142 x", "1218 x", "8517710000")),
        ):
            with self.subTest(template=name):
                result = build_datasheet_pdf(
                    self.output_pdf,
                    REPO_ROOT / "Templates" / name,
                    self.extract_workbook,
                    project_name="Prototype 5800",
                    radiation_frequencies_ghz=[],
                )
                self.assertEqual(result["Antenna Name"], "Prototype 5800")
                self.assertEqual(result["Product ID"], "text_placeholder")
                with fitz.open(self.output_pdf) as pdf:
                    first_page = pdf[0].get_text()
                    text = "\n".join(page.get_text() for page in pdf)
                    self.assertIn("Prototype 5800", first_page)
                    self.assertIn("text_placeholder", first_page)
                    self.assertIn("19.5 dBi", first_page)
                    self.assertIn("Dimensions placeholder", first_page)
                    self.assertIn("ANTENNA GAIN", pdf[1].get_text())
                    self.assertNotIn("PRODUCT_ID_PLACEHOLDER", text)
                    self.assertNotIn("lorem ipsum", text.lower())
                    for example in examples:
                        self.assertNotIn(example, text)
                    if "Netqui" in name:
                        self.assertIn("MANUFACTURER INFORMATION", text)
                        self.assertIn("sales@netqui.com", text)

    @pytest.mark.export_acceptance
    def test_empty_radiation_selection_removes_pattern_content_in_bundled_templates(self) -> None:
        for name in ("Datasheet - RFE.pdf", "Datasheet - Netqui - 1Pol.pdf"):
            with self.subTest(template=name):
                template = REPO_ROOT / "Templates" / name
                build_datasheet_pdf(
                    self.output_pdf, template, self.extract_workbook, radiation_frequencies_ghz=[],
                )
                with fitz.open(self.output_pdf) as output, fitz.open(template) as source:
                    self.assertEqual(output.page_count, source.page_count)
                    chart_page = output[1]
                    text = chart_page.get_text().upper()
                    self.assertIn("ANTENNA GAIN", text)
                    self.assertIn("ANTENNA BEAMWIDTH", text)
                    if "Netqui" in name:
                        self.assertIn("VSWR", text)
                    self.assertNotIn("AZIMUTH PATTERN", text)
                    self.assertNotIn("ELEVATION PATTERN", text)
                    self.assertNotIn("RADIATION PATTERNS", text)
                    self.assertNotIn("PORT PATTERN", text)
                    self.assertFalse(_collect_chart_slots(chart_page))
                    self.assertTrue(any(drawing.get("fill") == (0, 1, 0) for drawing in chart_page.get_drawings()))

    def test_build_replacements_from_workbook(self) -> None:
        replacements = build_replacements_from_workbook(self.extract_workbook)

        self.assertEqual(replacements["Frequency Range"], "4900 - 7125 MHz")
        self.assertEqual(replacements["Gain"], "19.5 dBi")
        self.assertEqual(replacements["Azimuth Beam Width -3 dB/-6dB"], "H 20°, V 20° / H 30°, V 29°")
        self.assertEqual(replacements["Elevation Beam Width -3 dB/-6dB"], "H 20°, V 20° / H 29°, V 30°")
        self.assertEqual(replacements["Beam Efficiency"], "98 %*")
        self.assertEqual(replacements["Front-to-Back Ratio"], "28 dB")
        self.assertEqual(replacements["VSWR"], "<1.9")
        self.assertNotIn("Polarization", replacements)
        self.assertEqual(replacements["Impedance"], "50 Ohm")

    def test_build_replacements_from_workbook_handles_single_far_field_summary(self) -> None:
        ffs_summary = pd.DataFrame(
            [
                {
                    "source_file": "TWB-DQ-47-26.ffs",
                    "polarization": "TWB-DQ-47-26",
                    "points_used": 7,
                    "freq_min_GHz": 4.4,
                    "freq_max_GHz": 5.0,
                    "max_gain_dBi_in_range": 26.1959,
                    "avg_gain_dBi_in_range": 25.7641,
                    "avg_azimuth_bw_3dB_deg": 8.1437,
                    "avg_azimuth_bw_6dB_deg": 11.3822,
                    "avg_elevation_bw_3dB_deg": 7.3283,
                    "avg_elevation_bw_6dB_deg": 10.0008,
                    "avg_beam_efficiency_percent": 60.7781,
                    "avg_front_to_back_dB": 32.3559,
                }
            ]
        )
        touchstone_summary = pd.DataFrame(
            [
                {
                    "touchstone_file": "TWB-DQ-47-26.s1p",
                    "port": "Port 1",
                    "points_used": 201,
                    "freq_min_GHz": 4.4,
                    "freq_max_GHz": 5.0,
                    "max_vswr_in_range": 3.1332,
                    "avg_vswr_in_range": 1.7272,
                    "reference_impedance_ohm": 50,
                }
            ]
        )
        with pd.ExcelWriter(self.extract_workbook) as writer:
            ffs_summary.to_excel(writer, sheet_name="ffs_summary", index=False)
            touchstone_summary.to_excel(writer, sheet_name="touchstone_summary", index=False)

        replacements = build_replacements_from_workbook(self.extract_workbook)

        self.assertEqual(replacements["Azimuth Beam Width -3 dB/-6dB"], "8\N{DEGREE SIGN} / 11\N{DEGREE SIGN}")
        self.assertEqual(replacements["Elevation Beam Width -3 dB/-6dB"], "7\N{DEGREE SIGN} / 10\N{DEGREE SIGN}")
        self.assertNotIn("Polarization", replacements)

    def test_missing_beamwidth_preserves_other_threshold_and_polarization(self) -> None:
        sheets = pd.read_excel(self.extract_workbook, sheet_name=None)
        summary = sheets["ffs_summary"]
        summary.loc[0, "avg_elevation_bw_3dB_deg"] = float("nan")
        for rows, expected in ((2, "H N/A, V 20° / H 29°, V 30°"), (1, "N/A / 29°")):
            with self.subTest(rows=rows):
                with pd.ExcelWriter(self.extract_workbook) as writer:
                    summary.iloc[:rows].to_excel(writer, sheet_name="ffs_summary", index=False)
                    sheets["touchstone_summary"].to_excel(writer, sheet_name="touchstone_summary", index=False)
                replacements = build_replacements_from_workbook(self.extract_workbook)
                self.assertEqual(replacements["Elevation Beam Width -3 dB/-6dB"], expected)

    def test_build_datasheet_pdf_replaces_template_values(self) -> None:
        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
        )

        self.assertTrue(self.output_pdf.exists())
        with fitz.open(self.output_pdf) as doc:
            text = doc[0].get_text()

        self.assertIn("4900 - 7125 MHz", text)
        self.assertIn("19.5 dBi", text)
        self.assertIn("H 20°, V 20° / H 30°, V 29°", text)
        self.assertIn("H 20°, V 20° / H 29°, V 30°", text)
        self.assertIn("98 %*", text)
        self.assertIn("28 dB", text)
        self.assertIn("<1.9", text)
        self.assertNotIn("16.0 dBi", text)

    def test_extract_page_spans_uses_text_only_extraction(self) -> None:
        class FakePage:
            def __init__(self) -> None:
                self.kind: str | None = None
                self.kwargs: dict[str, object] = {}

            def get_text(self, kind: str, **kwargs: object) -> dict[str, object]:
                self.kind = kind
                self.kwargs = kwargs
                return {
                    "blocks": [
                        {
                            "lines": [
                                {
                                    "spans": [
                                        {
                                            "text": "Value",
                                            "bbox": (1.0, 2.0, 3.0, 4.0),
                                            "origin": (1.0, 4.0),
                                            "font": "helv",
                                            "size": 7.0,
                                            "color": 0,
                                        }
                                    ]
                                }
                            ]
                        }
                    ]
                }

        page = FakePage()

        spans = _extract_page_spans(page)  # type: ignore[arg-type]

        self.assertEqual(page.kind, "dict")
        self.assertEqual(page.kwargs.get("flags"), fitz.TEXTFLAGS_TEXT)
        self.assertEqual([span.text for span in spans], ["Value"])

    def test_load_technical_data_workbook_reads_first_sheet_key_value_rows(self) -> None:
        self._write_technical_workbook(
            [
                ("Antenna Name", "Sample Horn"),
                ("Product ID", "SH123"),
                ("", "ignored"),
                ("Radio Connection", "Old connector"),
                ("Radio Connection", "New connector"),
                ("Antenna Type", None),
            ]
        )

        entries = load_technical_data_workbook(self.technical_workbook)
        by_label = {entry.label: entry.value for entry in entries}

        self.assertEqual(by_label["Antenna Name"], "Sample Horn")
        self.assertEqual(by_label["Product ID"], "SH123")
        self.assertEqual(by_label["Radio Connection"], "New connector")
        self.assertEqual(by_label["Antenna Type"], "")
        self.assertNotIn("", by_label)

    def test_load_technical_data_workbook_accepts_label_only_rows(self) -> None:
        pd.DataFrame(["Antenna Name", "Product ID", "Radio Connection"]).to_excel(
            self.technical_workbook,
            sheet_name="Sheet1",
            index=False,
            header=False,
        )

        entries = load_technical_data_workbook(self.technical_workbook)
        by_label = {entry.label: entry.value for entry in entries}

        self.assertEqual(by_label["Antenna Name"], "")
        self.assertEqual(by_label["Product ID"], "")
        self.assertEqual(by_label["Radio Connection"], "")

    def test_load_technical_data_workbook_accepts_section_label_value_rows(self) -> None:
        pd.DataFrame(
            [
                ("Section", "Label", "Value"),
                ("Performance", "Gain", "Manual gain should not override"),
                ("Mechanical Data", "Custom Mechanical", "Mechanical custom value"),
                ("Mechanical Data", "Custom Mechanical", "Mechanical custom final value"),
            ]
        ).to_excel(self.technical_workbook, sheet_name="Sheet1", index=False, header=False)

        entries = load_technical_data_workbook(self.technical_workbook)

        self.assertEqual([(entry.section, entry.label, entry.value) for entry in entries], [
            ("Performance", "Gain", "Manual gain should not override"),
            ("Mechanical Data", "Custom Mechanical", "Mechanical custom final value"),
        ])

    def test_table_resolver_keeps_calculated_performance_authoritative(self) -> None:
        tables = resolve_datasheet_tables(
            {"Gain": "19.5 dBi"},
            [
                DatasheetTableRow(section="Performance", label="Gain", value="Manual gain"),
                DatasheetTableRow(section="Performance", label="Custom Performance", value="Custom performance value"),
            ],
            adapter=RFE_TEMPLATE_ADAPTER,
        )

        self.assertEqual(row_for_fixed_label(tables, "Gain").value, "19.5 dBi")
        extras = extra_rows_for_sections(tables, used_keys={"gain"}, section_filter=is_electrical_section)

        self.assertEqual([(row.label, row.value) for row in extras], [("Custom Performance", "Custom performance value")])

    def test_table_resolver_uses_excel_as_only_polarization_source(self) -> None:
        tables = resolve_datasheet_tables(
            {"Gain": "19.5 dBi"},
            [
                DatasheetTableRow(section="Electrical Data", label="Polarization", value="Single linear, Vertical"),
                DatasheetTableRow(section="Performance", label="Gain", value="Manual gain"),
            ],
            adapter=NETQUI_TEMPLATE_ADAPTER,
        )

        self.assertEqual(row_for_fixed_label(tables, "Polarization").value, "Single linear, Vertical")
        self.assertEqual(row_for_fixed_label(tables, "Gain").value, "19.5 dBi")

        missing = resolve_datasheet_tables({"Gain": "19.5 dBi"}, [], adapter=NETQUI_TEMPLATE_ADAPTER)
        self.assertIsNone(row_for_fixed_label(missing, "Polarization"))

    def test_table_resolver_maps_netqui_template_aliases(self) -> None:
        tables = resolve_datasheet_tables(
            {},
            [
                DatasheetTableRow(section="Mechanical Data", label="Radio Connection", value="Waveguide input"),
                DatasheetTableRow(section="Mechanical Data", label="Materials", value="Aluminium"),
            ],
            adapter=NETQUI_TEMPLATE_ADAPTER,
        )

        self.assertEqual(row_for_fixed_label(tables, "RF Connection").value, "Waveguide input")
        self.assertEqual(row_for_fixed_label(tables, "Material").value, "Aluminium")

    def test_build_datasheet_pdf_populates_technical_data_and_marks_missing_values(self) -> None:
        self._write_template_pdf(add_technical_data=True)
        self._write_technical_workbook(
            [
                ("Antenna Name", "Sample Horn"),
                ("Product ID", "SH123"),
                ("Radio Connection", "Waveguide input"),
                ("Antenna Type", ""),
                ("Custom Field", "Custom Value"),
            ]
        )

        replacements = build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
            technical_data_workbook=self.technical_workbook,
        )

        self.assertEqual(replacements["Antenna Name"], "Sample Horn")
        self.assertEqual(replacements["Product ID"], "SH123")
        with fitz.open(self.output_pdf) as doc:
            page = doc[0]
            page_text = page.get_text()
            placeholder_spans = [
                span
                for block in page.get_text("dict").get("blocks", [])
                for line in block.get("lines", [])
                for span in line.get("spans", [])
                if str(span.get("text", "")).strip() == "text_placeholder"
            ]
            custom_span = next(span for span in _extract_page_spans(page) if span.text == "Custom Field")
            line_ys = sorted(
                {
                    round(drawing["rect"].y0, 3)
                    for drawing in page.get_drawings()
                    if drawing.get("rect")
                    and abs(drawing["rect"].y1 - drawing["rect"].y0) <= 0.2
                    and 35.0 <= drawing["rect"].x0 <= 38.0
                    and drawing["rect"].x1 >= 250.0
                }
            )
            previous_line = max(y for y in line_ys if y < custom_span.origin[1])
            custom_bottom_line = min(y for y in line_ys if y > custom_span.bbox.y1)

        self.assertIn("Sample Horn", page_text)
        self.assertIn("SH123", page_text)
        self.assertIn("Waveguide input", page_text)
        self.assertIn("Custom Field", page_text)
        self.assertIn("Custom Value", page_text)
        self.assertIn("text_placeholder", page_text)
        self.assertIn(f"1/2 Sample Horn Rev {datetime.now().strftime('%m-%Y')}", page_text)
        self.assertNotIn("Rev 09-2025", page_text)
        self.assertTrue(placeholder_spans)
        self.assertTrue(any(((span["color"] >> 16) & 0xFF) > 180 for span in placeholder_spans))
        self.assertNotIn("Template connector", page_text)
        self.assertLess(custom_bottom_line - previous_line, 16.0)

    def test_build_datasheet_pdf_uses_rfe_v2_technical_data_profile(self) -> None:
        self._write_template_pdf(
            add_technical_data=True,
            technical_rows=[
                ("Radio Connection", "Template connector"),
                ("Pole Mounting Diameter", "Template pole"),
                ("Wind Load", "Template wind"),
                ("Effective Projected Area", "Template area"),
                ("Temperature", "Template temperature"),
                ("Mechanical Adjustment", "Template adjustment"),
                ("Weight", "Template weight"),
                ("Single Unit", "Template single unit"),
            ],
        )
        pd.DataFrame(
            [
                ["General", None, None],
                ["Product name", None, "45° Asymmetrical Horn Antenna"],
                ["Product ID", None, "AH45WB"],
                ["Performance", None, None],
                ["Polarization", None, "Dual Linear H + V"],
                ["Dimensions", None, None],
                ["Size Single Unit [mm]", "X", 560],
                [None, "Y", 450],
                [None, "Z", 190],
                ["Weight Single Unit [kg]", "Netto", 2.7],
                [None, "Brutto", 4.1],
                ["Wind", None, None],
                ["Effective Projected Area [cm²]", "Front", 271],
                [None, "Side", 1018],
                ["Wind Load [N]", "Front", 33],
                [None, "Side", 123],
                ["Wind Load at speed [km/h]", None, 160],
                ["Technical Data", None, None],
                ["Radio Connection", None, "TwistPort Waveguide Connector"],
                ["Pole Mounting Diameter [mm]", "min", 40],
                [None, "max", 80],
                ["Temperature", "min", "-35°C"],
                [None, "max", "60°C"],
                ["Mechanical Adjustment", "Elevation", "+/- 20°"],
                [None, "Azimuth", "+/- 20°"],
            ]
        ).to_excel(self.technical_workbook, sheet_name="Sheet1", index=False, header=False)

        rfe_template = self.root / "Datasheet - RFE.pdf"
        self.template_pdf.replace(rfe_template)
        replacements = build_datasheet_pdf(
            output=self.output_pdf,
            template=rfe_template,
            extract_workbook=self.extract_workbook,
            technical_data_workbook=self.technical_workbook,
        )

        self.assertEqual(replacements["Antenna Name"], "45° Asymmetrical Horn Antenna")
        self.assertEqual(replacements["Product ID"], "AH45WB")
        with fitz.open(self.output_pdf) as doc:
            page_text = doc[0].get_text()

        self.assertIn("45° Asymmetrical Horn Antenna", page_text)
        self.assertIn("AH45WB", page_text)
        self.assertIn("TwistPort Waveguide Connector", page_text)
        self.assertIn("40-80 mm (1.6-3.1 inch)", page_text)
        self.assertIn("33/123 N - Front/Side at 160 km/h (100 mph)", page_text)
        self.assertIn("271/1018 cm² - Front/Side (42.0/157.8 in²)", page_text)
        self.assertIn("-35°C to +60°C (-31°F to +140°F)", page_text)
        self.assertIn("+/- 20° Elevation, +/- 20° Azimuth", page_text)
        self.assertIn("2.7 kg / 6.0 lbs - single unit", page_text)
        self.assertIn("560 x 450 x 190 mm (22.0 x 17.7 x 7.5 inch)", page_text)

    def test_technical_table_rows_shrink_to_replacement_content_height(self) -> None:
        self._write_template_pdf(
            add_technical_data=True,
            technical_rows=[
                ("Radio Connection", "Template connector"),
                ("Pole Mounting Diameter", "40-80 mm (1.6-3.1 inch)\nRecommended close to max"),
                ("Temperature", "Template temperature"),
            ],
            technical_row_steps=[12.0, 24.0, 12.0],
        )
        self._write_technical_workbook(
            [
                ("Antenna Name", "Sample Horn"),
                ("Product ID", "SH123"),
                ("Radio Connection", "Waveguide input"),
                ("Pole Mounting Diameter", "40-80 mm (1.6-3.1 inch)"),
                ("Temperature", "-35°C to +60°C (-31°F to +140°F)"),
            ]
        )

        rfe_template = self.root / "Datasheet - RFE.pdf"
        self.template_pdf.replace(rfe_template)
        build_datasheet_pdf(
            output=self.output_pdf,
            template=rfe_template,
            extract_workbook=self.extract_workbook,
            technical_data_workbook=self.technical_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            page = doc[0]
            spans = _extract_page_spans(page)
            drawings = page.get_drawings()
        pole = next(span for span in spans if span.text == "Pole Mounting Diameter")
        temperature = next(span for span in spans if span.text == "Temperature")
        crossing_lines = [
            drawing["rect"]
            for drawing in drawings
            if drawing.get("rect")
            and abs(drawing["rect"].y1 - drawing["rect"].y0) <= 0.3
            and pole.bbox.y0 < drawing["rect"].y0 < pole.bbox.y1
            and drawing["rect"].x1 >= 250.0
        ]

        self.assertLess(temperature.origin[1] - pole.origin[1], 16.0)
        self.assertFalse(crossing_lines)

    def test_netqui_placeholder_header_replaces_sku_inside_span_and_footer_date(self) -> None:
        entries = [
            DatasheetTableRow(label="Antenna Name", value="Sample Horn", canonical_key="antenna name"),
            DatasheetTableRow(label="SKU", value="SH123", canonical_key="product id"),
        ]
        with fitz.open() as doc:
            page = doc.new_page(width=596.0, height=842.0)
            page.insert_text((40.0, 80.0), "ANTENNA NAME", fontsize=12, fontname="helv")
            page.insert_text((40.0, 100.0), "SKU: PRODUCT_ID_PLACEHOLDER", fontsize=12, fontname="helv")
            page.insert_text((40.0, 800.0), "05-2025 v1", fontsize=7, fontname="helv")

            registered_fonts: set[str] = set()
            _replace_header_placeholders(doc, entries, registered_fonts=registered_fonts)
            _update_footer_dates(doc, datetime(2026, 4, 29), registered_fonts=registered_fonts)

            text = page.get_text()

        self.assertIn("Sample Horn", text)
        self.assertIn("SKU: SH123", text)
        self.assertIn("04-2026", text)
        self.assertNotIn("PRODUCT_ID_PLACEHOLDER", text)
        self.assertNotIn("05-2025 v1", text)

    def test_build_datasheet_pdf_adds_sectioned_custom_rows_without_overriding_generated_values(self) -> None:
        self._write_template_pdf(add_technical_data=True)
        pd.DataFrame(
            [
                ("Section", "Label", "Value"),
                ("Technical Data", "Antenna Name", "Sample Horn"),
                ("Technical Data", "Product ID", "SH123"),
                ("Technical Data", "Radio Connection", "Waveguide input"),
                ("Technical Data", "Custom Technical Note", "Custom technical value"),
                ("Performance", "Gain", "Manual gain"),
                ("Performance", "Custom Performance Note", "Custom performance value"),
            ]
        ).to_excel(self.technical_workbook, sheet_name="Sheet1", index=False, header=False)

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
            technical_data_workbook=self.technical_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            page_text = "\n".join(page.get_text() for page in doc)

        self.assertIn("Custom Technical Note", page_text)
        self.assertIn("Custom technical value", page_text)
        self.assertIn("Custom Performance Note", page_text)
        self.assertIn("Custom performance value", page_text)
        self.assertIn("19.5 dBi", page_text)
        self.assertNotIn("Manual gain", page_text)

    def test_build_datasheet_pdf_restores_missing_rfe_technical_separator_segments(self) -> None:
        self._write_template_pdf(add_technical_data=True, omit_first_technical_value_separator=True)
        self._write_technical_workbook(
            [
                ("Antenna Name", "Sample Horn"),
                ("Product ID", "SH123"),
                ("Radio Connection", "Waveguide input"),
            ]
        )

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
            technical_data_workbook=self.technical_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            page = doc[0]
            radio_span = next(span for span in _extract_page_spans(page) if span.text == "Radio Connection")
            restored_lines = [
                drawing["rect"]
                for drawing in page.get_drawings()
                if drawing.get("rect")
                and radio_span.bbox.y1 < drawing["rect"].y0 < radio_span.bbox.y1 + 8.0
                and abs(drawing["rect"].y1 - drawing["rect"].y0) <= 0.3
                and drawing["rect"].x0 <= 37.0
                and drawing["rect"].x1 >= 298.0
            ]

        self.assertTrue(restored_lines)

    def test_build_datasheet_pdf_matches_alternate_performance_labels(self) -> None:
        self._write_template_pdf(
            field_rows=[
                ("Frequency Range", "Old frequency"),
                ("Nominal Gain", "Old gain"),
                ("Beamwidth H plane.", "Old H-plane beamwidth"),
                ("Beamwidth E plane.", "Old E-plane beamwidth"),
                ("VSWR", "Old VSWR"),
                ("Polarization", "Old polarization"),
                ("Nominal Impedance", "Old impedance"),
            ]
        )

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            page_text = doc[0].get_text()

        self.assertIn("4900 - 7125 MHz", page_text)
        self.assertIn("19.5 dBi", page_text)
        self.assertIn("H 20°, V 20° / H 30°, V 29°", page_text)
        self.assertIn("H 20°, V 20° / H 29°, V 30°", page_text)
        self.assertIn("<1.9", page_text)
        self.assertIn("text_placeholder", page_text)
        self.assertIn("50 Ohm", page_text)
        self.assertNotIn("Old gain", page_text)

    def test_build_datasheet_pdf_netqui_template_marks_missing_technical_values(self) -> None:
        self._write_netqui_technical_template_pdf()
        self._write_technical_workbook(
            [
                ("Antenna Name", ""),
                ("Product ID", ""),
                ("Antenna Type", ""),
                ("Dimensions (LxWxD)", ""),
                ("Weight", ""),
            ]
        )

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
            technical_data_workbook=self.technical_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            page_text = doc[0].get_text()

        self.assertIn("text_placeholder", page_text)
        self.assertIn("4900 - 7125 MHz", page_text)
        self.assertIn("19.5 dBi", page_text)
        self.assertIn("50 Ohm", page_text)
        self.assertNotIn("Log-periodic Antenna", page_text)
        self.assertNotIn("1142 x 200 x 618 mm", page_text)
        self.assertNotIn("6.7 kg", page_text)

    def test_build_datasheet_pdf_netqui_template_lowers_table_text_for_visual_centering(self) -> None:
        self._write_netqui_technical_template_pdf()
        self._write_technical_workbook(
            [
                ("Antenna Name", ""),
                ("Product ID", ""),
            ]
        )

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
            technical_data_workbook=self.technical_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            spans = _extract_page_spans(doc[0])

        frequency_value = next(span for span in spans if span.text == "4900 - 7125 MHz")
        value_center_y = (frequency_value.bbox.y0 + frequency_value.bbox.y1) / 2.0
        self.assertGreater(value_center_y, 450.5)

    def test_build_datasheet_pdf_netqui_template_uses_aliases_and_sectioned_extra_rows(self) -> None:
        self._write_netqui_technical_template_pdf()
        pd.DataFrame(
            [
                ("Section", "Label", "Value"),
                ("Technical Data", "Antenna Name", "Sample Horn"),
                ("Technical Data", "Product ID", "SH123"),
                ("Technical Data", "Radio Connection", "Waveguide input"),
                ("Mechanical Data", "Custom Mechanical Note", "Mechanical custom value"),
                ("Electrical Data", "Custom Electrical Note", "Electrical custom value"),
                ("Electrical Data", "Polarization", "Single linear, Vertical"),
                ("Performance", "Gain", "Manual gain"),
            ]
        ).to_excel(self.technical_workbook, sheet_name="Sheet1", index=False, header=False)

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
            technical_data_workbook=self.technical_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            page_text = doc[0].get_text()

        self.assertIn("Waveguide input", page_text)
        self.assertIn("Custom", page_text)
        self.assertIn("Mechanical", page_text)
        self.assertIn("Note", page_text)
        self.assertIn("Mechanical custom value", page_text)
        self.assertIn("Custom Electrical", page_text)
        self.assertIn("Electrical custom value", page_text)
        self.assertIn("Single linear, Vertical", page_text)
        self.assertIn("19.5 dBi", page_text)
        self.assertNotIn("Manual gain", page_text)

    def test_exact_span_replacement_does_not_paint_white_background(self) -> None:
        with fitz.open() as doc:
            page = doc.new_page(width=200.0, height=80.0)
            page.draw_line((172.0, 36.0), (182.0, 36.0), color=(0.55, 0.55, 0.55), width=2.0)
            page.draw_rect(fitz.Rect(115.0, 28.0, 185.0, 44.0), color=None, fill=(1.0, 1.0, 1.0))
            page.draw_rect(fitz.Rect(125.0, 32.0, 170.0, 40.0), color=None, fill=(0.95, 0.55, 0.51))
            page.insert_text((20.0, 40.0), "PRODUCT_ID_PLACEHOLDER", fontsize=12.0, fontname="helv", color=(0, 0, 0))
            span = next(span for span in _extract_page_spans(page) if span.text == "PRODUCT_ID_PLACEHOLDER")

            _replace_exact_span_text(page, span, "SH123", registered_fonts=set())
            colored_artifacts = [
                drawing
                for drawing in page.get_drawings()
                if drawing.get("fill")
                and tuple(round(component, 2) for component in drawing["fill"][:3]) == (0.95, 0.55, 0.51)
            ]
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)

        self.assertFalse(colored_artifacts)
        found_preserved_line = False
        for y in range(int(33 * 2), int(39 * 2)):
            for x in range(int(172 * 2), int(182 * 2)):
                offset = (y * pix.width + x) * pix.n
                red, green, blue = pix.samples[offset : offset + 3]
                if max(red, green, blue) < 180:
                    found_preserved_line = True
                    break
            if found_preserved_line:
                break
        self.assertTrue(found_preserved_line)

    def test_build_datasheet_pdf_inserts_continuation_page_before_chart_page(self) -> None:
        self._write_template_pdf(add_technical_data=True)
        rows = [
            ("Antenna Name", "Sample Horn"),
            ("Product ID", "SH123"),
            ("Radio Connection", "Waveguide input"),
        ]
        rows.extend((f"Extra Field {index}", f"Extra Value {index}") for index in range(1, 18))
        self._write_technical_workbook(rows)

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
            technical_data_workbook=self.technical_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            self.assertEqual(doc.page_count, 3)
            self.assertIn("TECHNICAL DATA", doc[1].get_text())
            self.assertIn("Extra Field 17", doc[1].get_text())
            chart_text = doc[2].get_text()
            gain_rgb = self._pixel_rgb(doc[2], self.page2_gain_rect.tl + fitz.Point(self.page2_gain_rect.width / 2.0, self.page2_gain_rect.height / 2.0))

        self.assertNotIn("Gain H (IEEE)", chart_text)
        self.assertGreater(gain_rgb[1], 200)

    def test_build_datasheet_pdf_updates_pdf_metadata(self) -> None:
        self.output_pdf = self.root / "SH60WB_datasheet.pdf"
        self._write_template_pdf(
            metadata={
                "title": "AH60WB Datasheet",
                "author": "RF elements",
                "subject": "Legacy datasheet subject",
                "keywords": "wideband, horn",
                "creator": "Adobe InDesign 18.2 (Windows)",
                "producer": "Adobe PDF Library 17.0",
                "creationDate": "D:20241015155652+02'00'",
                "modDate": "D:20250902102701+02'00'",
                "trapped": "False",
            },
            xml_metadata=(
                '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
                '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
                "  <rdf:RDF xmlns:rdf=\"http://www.w3.org/1999/02/22-rdf-syntax-ns#\">\n"
                "    <rdf:Description rdf:about=\"\" xmlns:dc=\"http://purl.org/dc/elements/1.1/\">\n"
                "      <dc:title><rdf:Alt><rdf:li xml:lang=\"x-default\">AH60WB Datasheet</rdf:li></rdf:Alt></dc:title>\n"
                "    </rdf:Description>\n"
                "  </rdf:RDF>\n"
                "</x:xmpmeta>\n"
                '<?xpacket end="w"?>'
            ),
        )

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            metadata = doc.metadata
            xml_metadata = doc.get_xml_metadata() if hasattr(doc, "get_xml_metadata") else ""

        self.assertEqual(metadata["title"], "SH60WB Datasheet")
        self.assertEqual(metadata["subject"], "SH60WB Datasheet")
        self.assertEqual(metadata["author"], "RF elements")
        self.assertIn("SH60WB", metadata["keywords"])
        self.assertIn("datasheet", metadata["keywords"].lower())
        self.assertEqual(metadata["creator"], "Antenna Toolkit")
        self.assertEqual(metadata["producer"], "Antenna Toolkit (PyMuPDF)")
        self.assertEqual(metadata["creationDate"], "D:20241015155652+02'00'")
        self.assertNotEqual(metadata["modDate"], "D:20250902102701+02'00'")
        self.assertIn("SH60WB Datasheet", xml_metadata)
        self.assertNotIn("AH60WB Datasheet", xml_metadata)

    def test_build_datasheet_pdf_uses_metadata_author_override(self) -> None:
        self._write_template_pdf(
            metadata={
                "title": "AH60WB Datasheet",
                "author": "Template Author",
                "subject": "",
                "keywords": "",
                "creator": "Adobe InDesign 18.2 (Windows)",
                "producer": "Adobe PDF Library 17.0",
                "creationDate": "D:20241015155652+02'00'",
                "modDate": "D:20250902102701+02'00'",
            }
        )

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
            metadata_author="Custom Author",
        )

        with fitz.open(self.output_pdf) as doc:
            metadata = doc.metadata
            xml_metadata = doc.get_xml_metadata() if hasattr(doc, "get_xml_metadata") else ""

        self.assertEqual(metadata["author"], "Custom Author")
        self.assertIn("Custom Author", xml_metadata)
        self.assertNotIn("Template Author", xml_metadata)

    def test_build_datasheet_pdf_replaces_gain_and_beamwidth_images(self) -> None:
        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            page = doc[1]
            gain_rgb = self._pixel_rgb(page, self.page2_gain_rect.tl + fitz.Point(self.page2_gain_rect.width / 2.0, self.page2_gain_rect.height / 2.0))
            beamwidth_rgb = self._pixel_rgb(page, self.page2_beamwidth_rect.tl + fitz.Point(self.page2_beamwidth_rect.width / 2.0, self.page2_beamwidth_rect.height / 2.0))
            azimuth_rgb = self._pixel_rgb(page, self.page2_azimuth_rect.tl + fitz.Point(self.page2_azimuth_rect.width / 2.0, self.page2_azimuth_rect.height / 2.0))
            elevation_rgb = self._pixel_rgb(page, self.page2_elevation_rect.tl + fitz.Point(self.page2_elevation_rect.width / 2.0, self.page2_elevation_rect.height / 2.0))
            page2_text = page.get_text()
            page2_images = page.get_images(full=True)

        self.assertGreater(gain_rgb[1], 200)
        self.assertLess(gain_rgb[0], 80)
        self.assertGreater(beamwidth_rgb[0], 200)
        self.assertGreater(beamwidth_rgb[1], 200)
        self.assertGreater(azimuth_rgb[1], 200)
        self.assertGreater(azimuth_rgb[2], 200)
        self.assertGreater(elevation_rgb[0], 200)
        self.assertGreater(elevation_rgb[2], 200)
        self.assertNotIn("Gain H (IEEE)", page2_text)
        self.assertNotIn("Beamwidth Azimuth H -6 dB", page2_text)
        self.assertNotIn("Port Pattern Azimuth 5.5 GHz", page2_text)
        self.assertEqual(page2_images, [])

    def test_build_datasheet_pdf_keeps_azimuth_left_and_elevation_right(self) -> None:
        self._write_template_pdf(reverse_polar_slot_order=True)

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            page = doc[1]
            azimuth_rgb = self._pixel_rgb(page, self.page2_azimuth_rect.tl + fitz.Point(self.page2_azimuth_rect.width / 2.0, self.page2_azimuth_rect.height / 2.0))
            elevation_rgb = self._pixel_rgb(page, self.page2_elevation_rect.tl + fitz.Point(self.page2_elevation_rect.width / 2.0, self.page2_elevation_rect.height / 2.0))

        self.assertGreater(azimuth_rgb[1], 200)
        self.assertGreater(azimuth_rgb[2], 200)
        self.assertGreater(elevation_rgb[0], 200)
        self.assertGreater(elevation_rgb[2], 200)

    def test_build_datasheet_pdf_removes_template_legend_handles(self) -> None:
        self._write_template_pdf(add_legend_handles=True)

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
        )

        with fitz.open(self.output_pdf) as doc:
            page = doc[1]
            gain_handle_rgb = self._pixel_rgb(page, fitz.Point(345.0, 172.0))
            beamwidth_handle_rgb = self._pixel_rgb(page, fitz.Point(345.0, 330.0))
            polar_handle_rgb = self._pixel_rgb(page, fitz.Point(103.0, 608.0))

        for rgb in (gain_handle_rgb, beamwidth_handle_rgb, polar_handle_rgb):
            self.assertGreater(min(rgb), 220)

    @pytest.mark.export_acceptance
    def test_build_datasheet_pdf_adds_chart_continuation_for_large_figures(self) -> None:
        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
            cartesian_figure_width=48.0,
            cartesian_figure_height=20.16,
            polar_figure_size=36.0,
        )

        with fitz.open(self.output_pdf) as doc:
            self.assertGreater(doc.page_count, 2)
            self.assertIn("CHARTS CONTINUED", doc[2].get_text("text"))

    def test_separate_plot_and_legend_rects_shrinks_plot_when_legend_is_on_the_right(self) -> None:
        plot_rect = fitz.Rect(24.0, 120.0, 380.0, 240.0)
        legend_rect = fitz.Rect(300.0, 150.0, 420.0, 220.0)

        adjusted_plot, adjusted_legend = _separate_plot_and_legend_rects(plot_rect, legend_rect)

        self.assertLessEqual(adjusted_plot.x1, adjusted_legend.x0 - 5.9)
        self.assertEqual(adjusted_plot.y0, plot_rect.y0)
        self.assertEqual(adjusted_plot.y1, plot_rect.y1)

    def test_separate_plot_and_legend_rects_shrinks_plot_when_legend_is_below(self) -> None:
        plot_rect = fitz.Rect(24.0, 120.0, 240.0, 320.0)
        legend_rect = fitz.Rect(60.0, 270.0, 220.0, 360.0)

        adjusted_plot, adjusted_legend = _separate_plot_and_legend_rects(plot_rect, legend_rect)

        self.assertLessEqual(adjusted_plot.y1, adjusted_legend.y0 - 5.9)
        self.assertEqual(adjusted_plot.x0, plot_rect.x0)
        self.assertEqual(adjusted_plot.x1, plot_rect.x1)

    def test_layout_split_chart_rects_prefers_horizontal_for_gain_and_beamwidth(self) -> None:
        gain_plot, gain_legend = _layout_split_chart_rects(
            "gain",
            fitz.Rect(24.0, 120.0, 324.0, 240.0),
            fitz.Rect(360.0, 180.0, 420.0, 212.0),
        )
        beam_plot, beam_legend = _layout_split_chart_rects(
            "beamwidth",
            fitz.Rect(24.0, 280.0, 324.0, 400.0),
            fitz.Rect(360.0, 338.0, 438.0, 390.0),
        )

        self.assertLessEqual(gain_plot.x1, gain_legend.x0 - 5.9)
        self.assertLessEqual(beam_plot.x1, beam_legend.x0 - 5.9)
        self.assertAlmostEqual(gain_plot.width, beam_plot.width, delta=0.5)

    def test_layout_split_chart_rects_centers_polar_legend_below_plot(self) -> None:
        plot_rect, legend_rect = _layout_split_chart_rects(
            "azimuth",
            fitz.Rect(24.0, 460.0, 164.0, 600.0),
            fitz.Rect(28.0, 616.0, 162.0, 640.0),
        )

        self.assertLessEqual(plot_rect.y1, legend_rect.y0 - 5.9)
        self.assertAlmostEqual((plot_rect.x0 + plot_rect.x1) / 2.0, (legend_rect.x0 + legend_rect.x1) / 2.0, delta=0.5)

    def test_build_chart_replacements_keep_gain_and_beamwidth_same_width_and_center_polar_legends(self) -> None:
        with fitz.open(self.template_pdf) as doc:
            replacements = _build_chart_replacements(doc[1], self.output_pdf, self.extract_workbook)

        by_kind = {replacement.kind: replacement for replacement in replacements}

        self.assertAlmostEqual(by_kind["gain"].rect.width, by_kind["beamwidth"].rect.width, delta=0.5)
        assert by_kind["gain"].legend_rect is not None
        assert by_kind["beamwidth"].legend_rect is not None
        assert by_kind["azimuth"].legend_rect is not None
        assert by_kind["elevation"].legend_rect is not None
        self.assertLessEqual(by_kind["gain"].rect.x1, by_kind["gain"].legend_rect.x0 - 5.9)
        self.assertLessEqual(by_kind["beamwidth"].rect.x1, by_kind["beamwidth"].legend_rect.x0 - 5.9)
        self.assertAlmostEqual(
            (by_kind["azimuth"].rect.x0 + by_kind["azimuth"].rect.x1) / 2.0,
            (by_kind["azimuth"].legend_rect.x0 + by_kind["azimuth"].legend_rect.x1) / 2.0,
            delta=0.5,
        )
        self.assertAlmostEqual(
            (by_kind["elevation"].rect.x0 + by_kind["elevation"].rect.x1) / 2.0,
            (by_kind["elevation"].legend_rect.x0 + by_kind["elevation"].legend_rect.x1) / 2.0,
            delta=0.5,
        )

    def test_rfe_template_manifest_keeps_azimuth_left_and_elevation_right(self) -> None:
        self._write_template_pdf(reverse_polar_slot_order=True)

        with fitz.open(self.template_pdf) as doc:
            replacements = _build_chart_replacements(
                doc[1],
                self.output_pdf,
                self.extract_workbook,
                adapter=RFE_TEMPLATE_ADAPTER,
            )

        by_kind = {replacement.kind: replacement for replacement in replacements}
        self.assertLess(by_kind["azimuth"].rect.x0, by_kind["elevation"].rect.x0)
        self.assertEqual(by_kind["azimuth"].asset_path, self.azimuth_svg)
        self.assertEqual(by_kind["elevation"].asset_path, self.elevation_svg)

    def test_netqui_template_uses_e_and_h_plane_beamwidth_slots(self) -> None:
        self._write_netqui_chart_template_pdf()

        with fitz.open(self.template_pdf) as doc:
            replacements = _build_chart_replacements(doc[1], self.output_pdf, self.extract_workbook)

        by_kind = {replacement.kind: replacement for replacement in replacements}
        self.assertEqual(by_kind["gain"].asset_path, self.gain_svg)
        self.assertEqual(by_kind["vswr"].asset_path, self.vswr_svg)
        self.assertEqual(by_kind["beamwidth_e_plane"].asset_path, self.beamwidth_e_plane_h_svg)
        self.assertEqual(by_kind["beamwidth_h_plane"].asset_path, self.beamwidth_h_plane_h_svg)
        self.assertLess(by_kind["gain"].rect.x0, by_kind["vswr"].rect.x0)
        self.assertEqual(by_kind["gain"].legend_asset_path, self.gain_legend_svg)
        self.assertEqual(by_kind["vswr"].legend_asset_path, self.vswr_legend_svg)
        self.assertLess(by_kind["gain"].rect.x1, by_kind["gain"].legend_rect.x0)
        self.assertLess(by_kind["vswr"].rect.x1, by_kind["vswr"].legend_rect.x0)
        self.assertLess(by_kind["beamwidth_e_plane"].erase_rect.x0, by_kind["beamwidth_h_plane"].erase_rect.x0)
        self.assertLess(by_kind["beamwidth_e_plane"].rect.x1, by_kind["beamwidth_e_plane"].legend_rect.x0)
        self.assertLess(by_kind["beamwidth_h_plane"].rect.x1, by_kind["beamwidth_h_plane"].legend_rect.x0)
        self.assertEqual(by_kind["beamwidth_e_plane"].legend_asset_path, self.beamwidth_e_plane_h_legend_svg)
        self.assertEqual(by_kind["beamwidth_h_plane"].legend_asset_path, self.beamwidth_h_plane_h_legend_svg)

    def test_netqui_template_manifest_assigns_fixed_chart_slots(self) -> None:
        gain_rect, vswr_rect, e_plane_rect, h_plane_rect = self._write_netqui_chart_template_pdf()

        with fitz.open(self.template_pdf) as doc:
            replacements = _build_chart_replacements(
                doc[1],
                self.output_pdf,
                self.extract_workbook,
                adapter=NETQUI_TEMPLATE_ADAPTER,
            )

        by_kind = {replacement.kind: replacement for replacement in replacements}
        self.assertEqual(by_kind["gain"].asset_path, self.gain_svg)
        self.assertEqual(by_kind["vswr"].asset_path, self.vswr_svg)
        self.assertEqual(by_kind["beamwidth_e_plane"].asset_path, self.beamwidth_e_plane_h_svg)
        self.assertEqual(by_kind["beamwidth_h_plane"].asset_path, self.beamwidth_h_plane_h_svg)
        self.assertAlmostEqual(by_kind["gain"].rect.x0, gain_rect.x0, delta=0.1)
        self.assertAlmostEqual(by_kind["gain"].erase_rect.x1, gain_rect.x1, delta=0.1)
        self.assertLess(by_kind["gain"].rect.x1, by_kind["gain"].legend_rect.x0)
        self.assertEqual(by_kind["gain"].legend_asset_path, self.gain_legend_svg)
        self.assertAlmostEqual(by_kind["vswr"].rect.x0, vswr_rect.x0, delta=0.1)
        self.assertAlmostEqual(by_kind["vswr"].erase_rect.x1, vswr_rect.x1, delta=0.1)
        self.assertLess(by_kind["vswr"].rect.x1, by_kind["vswr"].legend_rect.x0)
        self.assertEqual(by_kind["vswr"].legend_asset_path, self.vswr_legend_svg)
        self.assertAlmostEqual(by_kind["beamwidth_e_plane"].erase_rect.x0, e_plane_rect.x0, delta=0.1)
        self.assertAlmostEqual(by_kind["beamwidth_h_plane"].erase_rect.x0, h_plane_rect.x0, delta=0.1)

    def test_netqui_1pol_template_resolves_before_generic_netqui(self) -> None:
        template_path = self.root / "Datasheet - Netqui - 1Pol.pdf"
        self._write_netqui_chart_template_pdf()
        self.template_pdf.replace(template_path)

        with fitz.open(template_path) as doc:
            adapter = resolve_template_adapter(template_path, doc)

        self.assertEqual(adapter.key, "netqui_1pol")

    def test_netqui_1pol_placeholder_template_resolves_before_regular_1pol(self) -> None:
        template_path = self.root / "Datasheet - Netqui - 1Pol.pdf"
        self._write_netqui_chart_template_pdf()
        self.template_pdf.replace(template_path)
        temp_path = self.root / "template-with-packaging.pdf"
        with fitz.open(template_path) as doc:
            packaging_page = doc.new_page(width=596.0, height=842.0)
            packaging_page.insert_text((36.0, 48.0), "PACKAGING", fontsize=10.0, fontname="helv")
            packaging_page.insert_text((36.0, 72.0), "MANUFACTURER INFORMATION", fontsize=10.0, fontname="helv")
            doc.save(temp_path)
        temp_path.replace(template_path)

        with fitz.open(template_path) as doc:
            adapter = resolve_template_adapter(template_path, doc)

        self.assertEqual(adapter.key, "netqui_1pol_placeholder")

    def test_netqui_separator_redraw_does_not_join_blank_bottom_rules(self) -> None:
        self._write_netqui_technical_template_pdf()
        with fitz.open(self.template_pdf) as doc:
            page = doc[0]
            y = 570.0
            page.draw_line((36.638, y), (138.0, y), color=(0.14, 0.12, 0.12), width=0.25)
            page.draw_line((138.4, y), (300.0, y), color=(0.14, 0.12, 0.12), width=0.25)

            _redraw_template_table_separators(page, NETQUI_1POL_TEMPLATE_ADAPTER)

            joined = [
                drawing
                for drawing in page.get_drawings()
                if (rect := drawing.get("rect")) is not None
                and abs(float(rect.y0) - y) <= 0.2
                and float(rect.x0) <= 37.0
                and float(rect.x1) >= 299.0
            ]

        self.assertFalse(joined)

    def test_netqui_1pol_manifest_assigns_seven_chart_slots(self) -> None:
        self._write_netqui_chart_template_pdf()
        update_artifact_manifest(
            self.root,
            "extract",
            gain=build_asset_record(self.gain_svg, legend_path=self.gain_legend_svg),
            vswr=build_asset_record(self.vswr_svg),
            beamwidth_planes=[
                build_asset_record(self.beamwidth_e_plane_h_svg, legend_path=self.beamwidth_e_plane_h_legend_svg, plane="e-plane", polarization="H"),
                build_asset_record(self.beamwidth_h_plane_h_svg, legend_path=self.beamwidth_h_plane_h_legend_svg, plane="h-plane", polarization="H"),
            ],
            polar_combined=[
                build_asset_record(self.combined_low_svg, legend_path=self.combined_low_legend_svg, frequency_ghz=4.9),
                build_asset_record(self.combined_mid_svg, legend_path=self.combined_mid_legend_svg, frequency_ghz=6.0),
                build_asset_record(self.combined_high_svg, legend_path=self.combined_high_legend_svg, frequency_ghz=7.125),
            ],
            polar_combined_planes=[
                build_asset_record(self.combined_eh_low_svg, legend_path=self.combined_eh_low_legend_svg, frequency_ghz=4.9, plane_mode="e-h-plane"),
                build_asset_record(self.combined_eh_mid_svg, legend_path=self.combined_eh_mid_legend_svg, frequency_ghz=6.0, plane_mode="e-h-plane"),
                build_asset_record(self.combined_eh_high_svg, legend_path=self.combined_eh_high_legend_svg, frequency_ghz=7.125, plane_mode="e-h-plane"),
            ],
        )
        manifest = load_artifact_manifest(self.root / "extract-artifacts.json", bookstem="extract")

        with fitz.open(self.template_pdf) as doc:
            replacements = _build_chart_replacements(
                doc[1],
                self.output_pdf,
                self.extract_workbook,
                adapter=NETQUI_1POL_TEMPLATE_ADAPTER,
                artifact_manifest=manifest,
            )

        by_kind = {replacement.kind: replacement for replacement in replacements}
        self.assertEqual(len(replacements), 7)
        self.assertEqual(by_kind["gain"].asset_path, self.gain_svg)
        self.assertEqual(by_kind["vswr"].asset_path, self.vswr_svg)
        self.assertEqual(by_kind["beamwidth_e_plane"].asset_path, self.beamwidth_e_plane_h_svg)
        self.assertEqual(by_kind["beamwidth_h_plane"].asset_path, self.beamwidth_h_plane_h_svg)
        self.assertEqual(by_kind["radiation_low"].asset_path, self.combined_eh_low_svg)
        self.assertEqual(by_kind["radiation_mid"].asset_path, self.combined_eh_mid_svg)
        self.assertEqual(by_kind["radiation_high"].asset_path, self.combined_eh_high_svg)
        self.assertEqual(by_kind["radiation_low"].legend_asset_path, self.combined_eh_low_legend_svg)
        self.assertEqual(by_kind["radiation_mid"].legend_asset_path, self.combined_eh_mid_legend_svg)
        self.assertEqual(by_kind["radiation_high"].legend_asset_path, self.combined_eh_high_legend_svg)
        self.assertLess(by_kind["radiation_low"].rect.y1, by_kind["radiation_low"].legend_rect.y0)
        self.assertAlmostEqual(by_kind["gain"].rect.x0, by_kind["beamwidth_e_plane"].rect.x0, delta=0.01)
        self.assertAlmostEqual(by_kind["gain"].rect.x1, by_kind["beamwidth_e_plane"].rect.x1, delta=0.01)
        self.assertAlmostEqual(by_kind["gain"].legend_rect.x0, by_kind["beamwidth_e_plane"].legend_rect.x0, delta=0.01)
        self.assertAlmostEqual(by_kind["vswr"].rect.x0, by_kind["beamwidth_h_plane"].rect.x0, delta=0.01)
        self.assertAlmostEqual(by_kind["vswr"].rect.x1, by_kind["beamwidth_h_plane"].rect.x1, delta=0.01)
        self.assertAlmostEqual(by_kind["vswr"].legend_rect.x0, by_kind["beamwidth_h_plane"].legend_rect.x0, delta=0.01)
        self.assertAlmostEqual(by_kind["gain"].rect.y0, by_kind["vswr"].rect.y0, delta=0.01)
        self.assertAlmostEqual(by_kind["beamwidth_e_plane"].rect.y0, by_kind["beamwidth_h_plane"].rect.y0, delta=0.01)

    def test_netqui_1pol_frequency_triplet_uses_closest_unique_combined_assets(self) -> None:
        with pd.ExcelWriter(self.extract_workbook) as writer:
            pd.DataFrame(
                [
                    {
                        "source_file": "sample.ffs",
                        "polarization": "Vertical",
                        "freq_min_GHz": 0.3,
                        "freq_max_GHz": 3.0,
                    }
                ]
            ).to_excel(writer, sheet_name="ffs_summary", index=False)
        assets = [
            (self.root / "polar_combined" / "extract-polar-0.300-GHz-combined.svg", 0.3),
            (self.root / "polar_combined" / "extract-polar-1.400-GHz-combined.svg", 1.4),
            (self.root / "polar_combined" / "extract-polar-1.700-GHz-combined.svg", 1.7),
            (self.root / "polar_combined" / "extract-polar-3.000-GHz-combined.svg", 3.0),
        ]
        for path, _frequency in assets:
            self._write_svg(path, "#2266aa", width=140, height=140)
        update_artifact_manifest(
            self.root,
            "extract",
            polar_combined=[build_asset_record(path, frequency_ghz=frequency) for path, frequency in assets],
        )
        manifest = load_artifact_manifest(self.root / "extract-artifacts.json", bookstem="extract")

        triplet = _find_combined_polar_triplet_assets(self.output_pdf, self.extract_workbook, manifest)

        self.assertEqual(triplet["low"], assets[0][0])
        self.assertEqual(triplet["mid"], assets[2][0])
        self.assertEqual(triplet["high"], assets[3][0])

    def test_netqui_1pol_placeholder_selects_six_unique_radiation_assets(self) -> None:
        assets = []
        for index, frequency in enumerate((4.9, 5.3, 5.8, 6.2, 6.7, 7.125), start=1):
            path = self.polar_combined_eh_dir / f"extract-polar-{frequency:.3f}-GHz-e-h-plane-combined.svg"
            legend = self.polar_combined_eh_dir / f"extract-polar-{frequency:.3f}-GHz-e-h-plane-combined-legend.svg"
            self._write_svg(path, f"#{index}{index}{index}{index}{index}{index}", width=140, height=140)
            self._write_svg(legend, "#ffffff", width=150, height=70)
            assets.append((path, legend, frequency))
        update_artifact_manifest(
            self.root,
            "extract",
            polar_combined_planes=[
                build_asset_record(path, legend_path=legend, frequency_ghz=frequency, plane_mode="e-h-plane")
                for path, legend, frequency in assets
            ],
        )
        manifest = load_artifact_manifest(self.root / "extract-artifacts.json", bookstem="extract")

        selected = _find_combined_polar_series_assets(
            self.output_pdf,
            self.extract_workbook,
            manifest,
            chart_key="polar_combined_planes",
            count=6,
        )

        self.assertEqual(selected, [path for path, _legend, _frequency in assets])

    def test_netqui_1pol_placeholder_replaces_six_radiation_slots_on_chart_page(self) -> None:
        self._write_netqui_chart_template_pdf()
        assets = []
        for index, frequency in enumerate((4.9, 5.3, 5.8, 6.2, 6.7, 7.125), start=1):
            path = self.polar_combined_eh_dir / f"extract-polar-{frequency:.3f}-GHz-e-h-plane-combined.svg"
            legend = self.polar_combined_eh_dir / f"extract-polar-{frequency:.3f}-GHz-e-h-plane-combined-legend.svg"
            self._write_svg(path, f"#{index}{index}{index}{index}{index}{index}", width=140, height=140)
            self._write_svg(legend, "#ffffff", width=150, height=70)
            assets.append((path, legend, frequency))
        update_artifact_manifest(
            self.root,
            "extract",
            gain=build_asset_record(self.gain_svg, legend_path=self.gain_legend_svg),
            vswr=build_asset_record(self.vswr_svg),
            beamwidth_planes=[
                build_asset_record(self.beamwidth_e_plane_h_svg, legend_path=self.beamwidth_e_plane_h_legend_svg, plane="e-plane", polarization="H"),
                build_asset_record(self.beamwidth_h_plane_h_svg, legend_path=self.beamwidth_h_plane_h_legend_svg, plane="h-plane", polarization="H"),
            ],
            polar_combined_planes=[
                build_asset_record(path, legend_path=legend, frequency_ghz=frequency, plane_mode="e-h-plane")
                for path, legend, frequency in assets
            ],
        )
        manifest = load_artifact_manifest(self.root / "extract-artifacts.json", bookstem="extract")

        with fitz.open(self.template_pdf) as doc:
            replacements = _build_netqui_1pol_placeholder_chart_replacements(
                doc[1],
                sorted(_collect_chart_slots(doc[1]), key=lambda slot: (slot.rect.y0, slot.rect.x0, slot.rect.y1, slot.rect.x1)),
                self.output_pdf,
                self.extract_workbook,
                manifest,
            )

        radiation = [replacement for replacement in replacements if replacement.kind.startswith("radiation_")]
        self.assertEqual(len(radiation), 6)
        self.assertEqual([replacement.asset_path for replacement in radiation], [path for path, _legend, _frequency in assets])
        self.assertLess(radiation[0].rect.y0, radiation[3].rect.y0)

    def test_selected_radiation_frequencies_match_exact_assets_only(self) -> None:
        update_artifact_manifest(
            self.root,
            "extract",
            polar_combined_planes=[
                build_asset_record(self.combined_eh_low_svg, legend_path=self.combined_eh_low_legend_svg, frequency_ghz=4.9, plane_mode="e-h-plane"),
                build_asset_record(self.combined_eh_mid_svg, legend_path=self.combined_eh_mid_legend_svg, frequency_ghz=6.0, plane_mode="e-h-plane"),
                build_asset_record(self.combined_eh_high_svg, legend_path=self.combined_eh_high_legend_svg, frequency_ghz=7.125, plane_mode="e-h-plane"),
            ],
        )
        manifest = load_artifact_manifest(self.root / "extract-artifacts.json", bookstem="extract")

        selected = _find_selected_combined_polar_assets(
            self.output_pdf,
            self.extract_workbook,
            [4.9, 7.125],
            manifest,
            chart_key="polar_combined_planes",
        )

        self.assertEqual(selected, [self.combined_eh_low_svg, self.combined_eh_high_svg])
        with self.assertRaisesRegex(ValueError, "Rerun Plots only or adjust the selected radiation frequencies"):
            _find_selected_combined_polar_assets(
                self.output_pdf,
                self.extract_workbook,
                [4.91],
                manifest,
                chart_key="polar_combined_planes",
            )

    def test_manifest_slot_asset_resolves_beam_efficiency_from_catalog(self) -> None:
        beam_efficiency_svg = self.root / "extract-beam-efficiency.svg"
        self._write_svg(beam_efficiency_svg, "#445566", width=300, height=120)
        update_artifact_manifest(
            self.root,
            "extract",
            beam_efficiency=build_asset_record(beam_efficiency_svg),
        )
        manifest = load_artifact_manifest(self.root / "extract-artifacts.json", bookstem="extract")

        with fitz.open(self.template_pdf) as doc:
            asset = _manifest_slot_asset(
                TemplateChartSlot("beam_efficiency", 0, "beam_efficiency"),
                self.output_pdf,
                self.extract_workbook,
                [],
                doc[0],
                manifest,
            )

        self.assertEqual(asset, beam_efficiency_svg)

    def test_netqui_1pol_selected_radiation_frequencies_replace_only_requested_assets(self) -> None:
        self._write_netqui_chart_template_pdf()
        update_artifact_manifest(
            self.root,
            "extract",
            gain=build_asset_record(self.gain_svg, legend_path=self.gain_legend_svg),
            vswr=build_asset_record(self.vswr_svg),
            beamwidth_planes=[
                build_asset_record(self.beamwidth_e_plane_h_svg, legend_path=self.beamwidth_e_plane_h_legend_svg, plane="e-plane", polarization="H"),
                build_asset_record(self.beamwidth_h_plane_h_svg, legend_path=self.beamwidth_h_plane_h_legend_svg, plane="h-plane", polarization="H"),
            ],
            polar_combined_planes=[
                build_asset_record(self.combined_eh_low_svg, legend_path=self.combined_eh_low_legend_svg, frequency_ghz=4.9, plane_mode="e-h-plane"),
                build_asset_record(self.combined_eh_mid_svg, legend_path=self.combined_eh_mid_legend_svg, frequency_ghz=6.0, plane_mode="e-h-plane"),
                build_asset_record(self.combined_eh_high_svg, legend_path=self.combined_eh_high_legend_svg, frequency_ghz=7.125, plane_mode="e-h-plane"),
            ],
        )
        manifest = load_artifact_manifest(self.root / "extract-artifacts.json", bookstem="extract")

        with fitz.open(self.template_pdf) as doc:
            replacements = _build_netqui_1pol_selected_chart_replacements(
                doc[1],
                sorted(_collect_chart_slots(doc[1]), key=lambda slot: (slot.rect.y0, slot.rect.x0, slot.rect.y1, slot.rect.x1)),
                self.output_pdf,
                self.extract_workbook,
                manifest,
                [7.125, 4.9],
            )

        radiation = [replacement for replacement in replacements if replacement.kind.startswith("radiation_")]
        self.assertEqual([replacement.asset_path for replacement in radiation], [self.combined_eh_high_svg, self.combined_eh_low_svg])
        self.assertEqual(len(radiation), 2)

    def test_rfe_selected_radiation_frequencies_stack_under_pattern_headings(self) -> None:
        self._write_template_pdf(reverse_polar_slot_order=True)
        azimuth_49 = self.polar_azimuth_dir / "extract-polar-azimuth-4.900-GHz.svg"
        azimuth_60 = self.polar_azimuth_dir / "extract-polar-azimuth-6.000-GHz.svg"
        elevation_49 = self.polar_elevation_dir / "extract-polar-elevation-4.900-GHz.svg"
        elevation_60 = self.polar_elevation_dir / "extract-polar-elevation-6.000-GHz.svg"
        for path in (azimuth_49, azimuth_60, elevation_49, elevation_60):
            self._write_svg(path, "#336699", width=140, height=140)
            self._write_svg(path.with_name(path.stem + "-legend.svg"), "#ffffff", width=150, height=70)
        update_artifact_manifest(
            self.root,
            "extract",
            gain=build_asset_record(self.gain_svg),
            beamwidth=build_asset_record(self.beamwidth_svg),
            polar_single=[
                build_asset_record(azimuth_49, legend_path=azimuth_49.with_name(azimuth_49.stem + "-legend.svg"), plane="azimuth", frequency_ghz=4.9),
                build_asset_record(elevation_49, legend_path=elevation_49.with_name(elevation_49.stem + "-legend.svg"), plane="elevation", frequency_ghz=4.9),
                build_asset_record(azimuth_60, legend_path=azimuth_60.with_name(azimuth_60.stem + "-legend.svg"), plane="azimuth", frequency_ghz=6.0),
                build_asset_record(elevation_60, legend_path=elevation_60.with_name(elevation_60.stem + "-legend.svg"), plane="elevation", frequency_ghz=6.0),
            ],
        )
        manifest = load_artifact_manifest(self.root / "extract-artifacts.json", bookstem="extract")

        with fitz.open(self.template_pdf) as doc:
            replacements, remaining, _base_slots = _build_rfe_selected_chart_replacements(
                doc[1],
                sorted(_collect_chart_slots(doc[1]), key=lambda slot: (slot.rect.y0, slot.rect.x0, slot.rect.y1, slot.rect.x1)),
                self.output_pdf,
                self.extract_workbook,
                manifest,
                RFE_TEMPLATE_ADAPTER,
                [4.9, 6.0],
            )

        by_kind = {replacement.kind: replacement for replacement in replacements}
        self.assertFalse(remaining)
        self.assertEqual(by_kind["azimuth_1"].asset_path, azimuth_49)
        self.assertEqual(by_kind["elevation_1"].asset_path, elevation_49)
        self.assertEqual(by_kind["azimuth_2"].asset_path, azimuth_60)
        self.assertEqual(by_kind["elevation_2"].asset_path, elevation_60)
        self.assertLess(by_kind["azimuth_1"].rect.y0, by_kind["azimuth_2"].rect.y0)
        self.assertAlmostEqual(by_kind["azimuth_1"].rect.x0, by_kind["azimuth_2"].rect.x0, delta=0.1)
        assert by_kind["azimuth_1"].legend_rect is not None
        self.assertAlmostEqual(
            (by_kind["azimuth_1"].rect.x0 + by_kind["azimuth_1"].rect.x1) / 2.0,
            (by_kind["azimuth_1"].legend_rect.x0 + by_kind["azimuth_1"].legend_rect.x1) / 2.0,
            delta=0.1,
        )
        self.assertAlmostEqual(by_kind["azimuth_1"].legend_rect.width, by_kind["azimuth_1"].rect.width, delta=0.1)
        self.assertLess(by_kind["azimuth_1"].rect.y1, by_kind["azimuth_1"].legend_rect.y0)
        legend_target = _legend_target_rect(by_kind["azimuth_1"], _shared_side_legend_scale(replacements))
        self.assertAlmostEqual(
            (by_kind["azimuth_1"].rect.x0 + by_kind["azimuth_1"].rect.x1) / 2.0,
            (legend_target.x0 + legend_target.x1) / 2.0,
            delta=0.1,
        )

    def test_rfe_selected_radiation_pages_remove_old_legends_and_use_template_heading_style(self) -> None:
        self._write_template_pdf(reverse_polar_slot_order=True)
        records = []
        for frequency in (4.9, 6.0, 7.1):
            azimuth = self.polar_azimuth_dir / f"extract-polar-azimuth-{frequency:.3f}-GHz.svg"
            elevation = self.polar_elevation_dir / f"extract-polar-elevation-{frequency:.3f}-GHz.svg"
            for path in (azimuth, elevation):
                legend = path.with_name(path.stem + "-legend.svg")
                self._write_svg(path, "#336699", width=140, height=140)
                self._write_svg(legend, "#ffffff", width=150, height=70)
            records.extend(
                [
                    build_asset_record(azimuth, legend_path=azimuth.with_name(azimuth.stem + "-legend.svg"), plane="azimuth", frequency_ghz=frequency),
                    build_asset_record(elevation, legend_path=elevation.with_name(elevation.stem + "-legend.svg"), plane="elevation", frequency_ghz=frequency),
                ]
            )
        update_artifact_manifest(
            self.root,
            "extract",
            gain=build_asset_record(self.gain_svg),
            beamwidth=build_asset_record(self.beamwidth_svg),
            polar_single=records,
        )
        manifest = load_artifact_manifest(self.root / "extract-artifacts.json", bookstem="extract")

        with fitz.open(self.template_pdf) as doc:
            _replace_chart_images(
                doc,
                self.output_pdf,
                self.extract_workbook,
                artifact_manifest=manifest,
                adapter=RFE_TEMPLATE_ADAPTER,
                selected_radiation_frequencies=[4.9, 6.0, 7.1],
            )
            first_page_text = doc[1].get_text()
            self.assertNotIn("Port Pattern", first_page_text)
            self.assertGreaterEqual(doc.page_count, 3)
            continuation_spans = _extract_page_spans(doc[2])
            azimuth_heading = next(span for span in continuation_spans if span.text == "AZIMUTH PATTERN")
            red = (azimuth_heading.color >> 16) & 0xFF
            green = (azimuth_heading.color >> 8) & 0xFF
            blue = azimuth_heading.color & 0xFF

        self.assertGreater(red, 200)
        self.assertLess(green, 80)
        self.assertLess(blue, 80)

    def test_build_chart_replacements_prefers_artifact_manifest_assets(self) -> None:
        manifest_gain_legend = self.root / "manifest-legends" / "gain-key.svg"
        manifest_beamwidth_legend = self.root / "manifest-legends" / "beamwidth-key.svg"
        manifest_azimuth_legend = self.root / "manifest-legends" / "azimuth-key.svg"
        manifest_elevation_legend = self.root / "manifest-legends" / "elevation-key.svg"
        for path in (manifest_gain_legend, manifest_beamwidth_legend, manifest_azimuth_legend, manifest_elevation_legend):
            self._write_svg(path, "#ffffff", width=140, height=70)
        update_artifact_manifest(
            self.root,
            "extract",
            gain=build_asset_record(self.manifest_gain_svg, legend_path=manifest_gain_legend),
            beamwidth=build_asset_record(self.manifest_beamwidth_svg, legend_path=manifest_beamwidth_legend),
            polar_single=[
                build_asset_record(self.manifest_azimuth_svg, legend_path=manifest_azimuth_legend, plane="azimuth", frequency_ghz=5.5),
                build_asset_record(self.manifest_elevation_svg, legend_path=manifest_elevation_legend, plane="elevation", frequency_ghz=5.5),
            ],
        )
        manifest = load_artifact_manifest(self.root / "extract-artifacts.json", bookstem="extract")

        with fitz.open(self.template_pdf) as doc:
            replacements = _build_chart_replacements(
                doc[1],
                self.output_pdf,
                self.extract_workbook,
                artifact_manifest=manifest,
            )

        by_kind = {replacement.kind: replacement for replacement in replacements}
        self.assertEqual(by_kind["gain"].asset_path, self.manifest_gain_svg)
        self.assertEqual(by_kind["beamwidth"].asset_path, self.manifest_beamwidth_svg)
        self.assertEqual(by_kind["azimuth"].asset_path, self.manifest_azimuth_svg)
        self.assertEqual(by_kind["elevation"].asset_path, self.manifest_elevation_svg)
        self.assertEqual(by_kind["gain"].legend_asset_path, manifest_gain_legend)
        self.assertEqual(by_kind["beamwidth"].legend_asset_path, manifest_beamwidth_legend)
        self.assertEqual(by_kind["azimuth"].legend_asset_path, manifest_azimuth_legend)
        self.assertEqual(by_kind["elevation"].legend_asset_path, manifest_elevation_legend)

    def test_missing_beamwidth_plane_asset_reports_plots_only_rerun(self) -> None:
        self.beamwidth_e_plane_h_svg.unlink()

        with self.assertRaisesRegex(ValueError, "Rerun Plots only.*missing E Plane beamwidth SVG"):
            _find_beamwidth_plane_asset(self.output_pdf, self.extract_workbook, "e-plane")

    def test_normalize_plot_widths_equalizes_gain_and_beamwidth(self) -> None:
        replacements = [
            ChartReplacement(
                "gain",
                fitz.Rect(10.0, 20.0, 210.0, 120.0),
                self.gain_svg,
                legend_rect=fitz.Rect(220.0, 30.0, 300.0, 90.0),
                legend_asset_path=self.gain_legend_svg,
            ),
            ChartReplacement(
                "beamwidth",
                fitz.Rect(12.0, 140.0, 172.0, 240.0),
                self.beamwidth_svg,
                legend_rect=fitz.Rect(182.0, 150.0, 292.0, 230.0),
                legend_asset_path=self.beamwidth_legend_svg,
            ),
        ]

        normalized = _normalize_plot_widths(replacements, {"gain", "beamwidth"})
        by_kind = {replacement.kind: replacement for replacement in normalized}

        self.assertAlmostEqual(by_kind["gain"].rect.width, by_kind["beamwidth"].rect.width, delta=0.01)
        self.assertEqual(by_kind["gain"].rect.x0, 10.0)
        self.assertEqual(by_kind["beamwidth"].rect.x0, 12.0)
        self.assertLessEqual(by_kind["gain"].rect.x1, replacements[0].legend_rect.x0)
        self.assertLessEqual(by_kind["beamwidth"].rect.x1, replacements[1].legend_rect.x0)

    @pytest.mark.export_acceptance
    def test_cartesian_svg_rect_reflects_custom_figure_size(self) -> None:
        default_svg = self.root / "default-cartesian.svg"
        square_svg = self.root / "square-cartesian.svg"
        default_svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="864pt" height="362.88pt" viewBox="0 0 864 362.88">'
            '<rect x="0" y="0" width="864" height="362.88" fill="#2266aa"/></svg>',
            encoding="utf-8",
        )
        square_svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="432pt" height="432pt" viewBox="0 0 432 432">'
            '<rect x="0" y="0" width="432" height="432" fill="#2266aa"/></svg>',
            encoding="utf-8",
        )
        target = fitz.Rect(24.0, 120.0, 324.0, 240.0)

        default_rect = _cartesian_svg_rect(target, default_svg)
        square_rect = _cartesian_svg_rect(target, square_svg)
        explicit_rect = _cartesian_svg_rect(target, default_svg, figure_width=6.0, figure_height=5.04)

        self.assertLess(square_rect.width, default_rect.width)
        self.assertLess(explicit_rect.width, default_rect.width)
        self.assertAlmostEqual(explicit_rect.height, default_rect.height, delta=0.1)
        self.assertAlmostEqual(square_rect.height, target.height, delta=0.1)
        self.assertGreater(square_rect.x0, target.x0)
        self.assertLess(square_rect.x1, target.x1)

    @pytest.mark.export_acceptance
    def test_polar_svg_rect_reflects_custom_figure_size(self) -> None:
        default_svg = self.root / "default-polar.svg"
        smaller_svg = self.root / "smaller-polar.svg"
        default_svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="648pt" height="648pt" viewBox="0 0 648 648">'
            '<rect x="0" y="0" width="648" height="648" fill="#2266aa"/></svg>',
            encoding="utf-8",
        )
        smaller_svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="432pt" height="432pt" viewBox="0 0 432 432">'
            '<rect x="0" y="0" width="432" height="432" fill="#2266aa"/></svg>',
            encoding="utf-8",
        )
        target = fitz.Rect(24.0, 460.0, 164.0, 600.0)

        default_rect = _polar_svg_rect(target, default_svg)
        smaller_rect = _polar_svg_rect(target, smaller_svg)
        explicit_rect = _polar_svg_rect(target, default_svg, figure_size=6.0)

        self.assertAlmostEqual(default_rect.width, target.width, delta=0.1)
        self.assertLess(smaller_rect.width, default_rect.width)
        self.assertLess(explicit_rect.width, default_rect.width)
        self.assertAlmostEqual(explicit_rect.width, explicit_rect.height, delta=0.1)
        self.assertAlmostEqual(smaller_rect.width, smaller_rect.height, delta=0.1)
        self.assertGreater(smaller_rect.x0, target.x0)
        self.assertGreater(smaller_rect.y0, target.y0)

    @pytest.mark.export_acceptance
    def test_reflow_chart_replacements_expands_cartesian_and_pushes_next_row(self) -> None:
        with fitz.open() as doc:
            page = doc.new_page(width=420.0, height=520.0)
            replacements = [
                ChartReplacement("gain", fitz.Rect(40.0, 70.0, 240.0, 150.0), self.gain_svg),
                ChartReplacement("beamwidth", fitz.Rect(40.0, 166.0, 240.0, 246.0), self.beamwidth_svg),
            ]

            pages = _reflow_chart_replacements(
                page,
                replacements,
                cartesian_figure_width=18.0,
                cartesian_figure_height=7.56,
                polar_figure_size=None,
            )

        self.assertEqual(len(pages), 1)
        by_kind = {replacement.kind: replacement for replacement in pages[0]}
        self.assertGreater(by_kind["gain"].rect.width, replacements[0].rect.width)
        self.assertGreater(by_kind["gain"].rect.height, replacements[0].rect.height)
        self.assertGreater(by_kind["beamwidth"].rect.y0, replacements[1].rect.y0)

    @pytest.mark.export_acceptance
    def test_reflow_chart_replacements_wraps_large_polar_plots(self) -> None:
        with fitz.open() as doc:
            page = doc.new_page(width=360.0, height=650.0)
            replacements = [
                ChartReplacement("azimuth", fitz.Rect(40.0, 70.0, 140.0, 170.0), self.azimuth_svg),
                ChartReplacement("elevation", fitz.Rect(170.0, 70.0, 270.0, 170.0), self.elevation_svg),
            ]

            pages = _reflow_chart_replacements(
                page,
                replacements,
                cartesian_figure_width=None,
                cartesian_figure_height=None,
                polar_figure_size=18.0,
            )

        self.assertEqual(len(pages), 1)
        self.assertGreater(pages[0][0].rect.width, replacements[0].rect.width)
        self.assertGreater(pages[0][1].rect.width, replacements[1].rect.width)
        self.assertGreater(pages[0][1].rect.y0, pages[0][0].rect.y0)

    @pytest.mark.export_acceptance
    def test_reflow_chart_replacements_adds_continuation_page_for_overflow(self) -> None:
        with fitz.open() as doc:
            page = doc.new_page(width=360.0, height=360.0)
            replacements = [
                ChartReplacement("gain", fitz.Rect(40.0, 70.0, 240.0, 150.0), self.gain_svg),
                ChartReplacement("beamwidth", fitz.Rect(40.0, 166.0, 240.0, 246.0), self.beamwidth_svg),
                ChartReplacement("azimuth", fitz.Rect(40.0, 262.0, 140.0, 342.0), self.azimuth_svg),
            ]

            pages = _reflow_chart_replacements(
                page,
                replacements,
                cartesian_figure_width=18.0,
                cartesian_figure_height=7.56,
                polar_figure_size=18.0,
            )

        self.assertGreater(len(pages), 1)
        self.assertEqual([replacement.kind for page_replacements in pages for replacement in page_replacements], ["gain", "beamwidth", "azimuth"])

    def test_shift_chart_replacement_moves_erase_rect_with_plot(self) -> None:
        replacement = ChartReplacement(
            "gain",
            fitz.Rect(40.0, 70.0, 240.0, 150.0),
            self.gain_svg,
            legend_rect=fitz.Rect(250.0, 80.0, 310.0, 130.0),
            legend_asset_path=self.gain_legend_svg,
            erase_rect=fitz.Rect(35.0, 65.0, 315.0, 155.0),
        )

        shifted = _shift_chart_replacement(replacement, 12.0, 18.0)

        self.assertEqual(tuple(shifted.rect), tuple(fitz.Rect(52.0, 88.0, 252.0, 168.0)))
        self.assertEqual(tuple(shifted.legend_rect), tuple(fitz.Rect(262.0, 98.0, 322.0, 148.0)))
        self.assertEqual(tuple(shifted.erase_rect), tuple(fitz.Rect(47.0, 83.0, 327.0, 173.0)))

    def test_gain_and_beamwidth_side_legends_share_the_same_scale(self) -> None:
        with fitz.open(self.template_pdf) as doc:
            replacements = _build_chart_replacements(doc[1], self.output_pdf, self.extract_workbook)

        by_kind = {replacement.kind: replacement for replacement in replacements}
        shared_scale = _shared_side_legend_scale(replacements)

        self.assertIsNotNone(shared_scale)
        gain_target = _legend_target_rect(by_kind["gain"], shared_scale)
        beamwidth_target = _legend_target_rect(by_kind["beamwidth"], shared_scale)

        gain_scale = min(gain_target.width / 140.0, gain_target.height / 70.0)
        beamwidth_scale = min(beamwidth_target.width / 180.0, beamwidth_target.height / 110.0)

        self.assertAlmostEqual(gain_scale, beamwidth_scale, delta=0.01)
        self.assertLessEqual(gain_target.width, by_kind["gain"].legend_rect.width)
        self.assertLessEqual(gain_target.height, by_kind["gain"].legend_rect.height)
        self.assertLessEqual(beamwidth_target.width, by_kind["beamwidth"].legend_rect.width)
        self.assertLessEqual(beamwidth_target.height, by_kind["beamwidth"].legend_rect.height)

    def test_polar_legends_use_same_scale_as_cartesian_legends(self) -> None:
        with fitz.open(self.template_pdf) as doc:
            replacements = _build_chart_replacements(doc[1], self.output_pdf, self.extract_workbook)

        by_kind = {replacement.kind: replacement for replacement in replacements}
        shared_scale = _shared_side_legend_scale(replacements)

        self.assertIsNotNone(shared_scale)
        beamwidth_target = _legend_target_rect(by_kind["beamwidth"], shared_scale)
        azimuth_target = _legend_target_rect(by_kind["azimuth"], shared_scale)

        beamwidth_scale = min(beamwidth_target.width / 180.0, beamwidth_target.height / 110.0)
        azimuth_scale = min(azimuth_target.width / 150.0, azimuth_target.height / 70.0)

        self.assertAlmostEqual(beamwidth_scale, azimuth_scale, delta=0.01)
        self.assertLessEqual(azimuth_target.width, by_kind["azimuth"].legend_rect.width)
        self.assertLessEqual(azimuth_target.height, by_kind["azimuth"].legend_rect.height)

    def test_svg_to_pdf_bytes_preserves_dashed_strokes(self) -> None:
        dashed_svg = self.root / "dashed.svg"
        dashed_svg.write_text(
            (
                '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="80" viewBox="0 0 240 80">'
                '<rect x="0" y="0" width="240" height="80" fill="#ffffff"/>'
                '<line x1="20" y1="24" x2="220" y2="24" stroke="#2bb3f3" stroke-width="8"/>'
                '<line x1="20" y1="56" x2="220" y2="56" stroke="#2bb3f3" stroke-width="8" stroke-dasharray="24 18"/>'
                "</svg>"
            ),
            encoding="utf-8",
        )

        pdf_bytes = _svg_to_pdf_bytes(dashed_svg)
        with fitz.open("pdf", pdf_bytes) as doc:
            pix = doc[0].get_pixmap(matrix=fitz.Matrix(4, 4), alpha=False)

        solid_runs = self._count_colored_runs(
            pix,
            y=96,
            rgb_min=(0, 120, 180),
            rgb_max=(120, 255, 255),
        )
        dashed_runs = self._count_colored_runs(
            pix,
            y=224,
            rgb_min=(0, 120, 180),
            rgb_max=(120, 255, 255),
        )

        self.assertEqual(solid_runs, 1)
        self.assertGreaterEqual(dashed_runs, 3)

    @pytest.mark.export_acceptance
    def test_chart_batch_placement_preserves_later_svg_glyphs(self) -> None:
        from matplotlib import pyplot as plt

        def write_cartesian_svg(path: Path, y_max: float, y_step: float) -> None:
            fig, ax = plt.subplots(figsize=(12.0, 5.04), dpi=120)
            ax.set_ylim(0.0, y_max)
            ax.set_yticks(list(range(0, int(y_max) + 1, int(y_step))))
            ax.plot([4.9, 7.2], [y_max * 0.25, y_max * 0.35])
            plt.tight_layout()
            fig.savefig(path, format="svg", bbox_inches="tight")
            plt.close(fig)

        gain_svg = self.root / "glyph-gain.svg"
        beamwidth_svg = self.root / "glyph-beamwidth.svg"
        write_cartesian_svg(gain_svg, 22.0, 2.0)
        write_cartesian_svg(beamwidth_svg, 100.0, 10.0)
        gain_rect = fitz.Rect(24.0, 30.0, 334.87, 159.53)
        beamwidth_rect = fitz.Rect(24.0, 220.0, 334.87, 349.53)

        with fitz.open() as combined_doc:
            combined_page = combined_doc.new_page(width=500.0, height=500.0)
            _place_chart_replacements_on_page(
                combined_page,
                [
                    ChartReplacement("gain", gain_rect, gain_svg),
                    ChartReplacement("beamwidth", beamwidth_rect, beamwidth_svg),
                ],
                replacement_rects_are_final=True,
            )
            combined_pix = combined_page.get_pixmap(matrix=fitz.Matrix(3.0, 3.0), clip=beamwidth_rect, alpha=False)

        with fitz.open() as beamwidth_doc:
            beamwidth_page = beamwidth_doc.new_page(width=500.0, height=500.0)
            _place_chart_replacements_on_page(
                beamwidth_page,
                [ChartReplacement("beamwidth", beamwidth_rect, beamwidth_svg)],
                replacement_rects_are_final=True,
            )
            beamwidth_pix = beamwidth_page.get_pixmap(matrix=fitz.Matrix(3.0, 3.0), clip=beamwidth_rect, alpha=False)

        self.assertEqual(combined_pix.samples, beamwidth_pix.samples)

    def test_redraw_chart_headings_preserves_vector_graphics(self) -> None:
        with fitz.open() as doc:
            page = doc.new_page(width=240.0, height=120.0)
            page.insert_text((30.0, 50.0), "ANTENNA BEAMWIDTH", fontsize=10.0, fontname="helv")
            heading = next(span for span in _extract_page_spans(page) if span.text == "ANTENNA BEAMWIDTH")
            page.draw_rect(fitz.Rect(40.0, 43.0, 45.0, 47.0), fill=(1.0, 0.0, 0.0), overlay=True)

            _redraw_chart_headings(page, [heading])

            self.assertTrue(any(drawing.get("fill") == (1.0, 0.0, 0.0) for drawing in page.get_drawings()))

    def test_build_replacements_from_workbook_does_not_emit_polarization(self) -> None:
        ffs_summary = pd.DataFrame(
            [
                {
                    "source_file": "sample_h.ffs",
                    "polarization": "Unknown",
                    "points_used": 24,
                    "freq_min_GHz": 4.9,
                    "freq_max_GHz": 7.125,
                    "max_gain_dBi_in_range": 19.4676,
                    "avg_gain_dBi_in_range": 18.4587,
                    "avg_azimuth_bw_3dB_deg": 20.3992,
                    "avg_azimuth_bw_6dB_deg": 30.2033,
                    "avg_elevation_bw_3dB_deg": 20.2844,
                    "avg_elevation_bw_6dB_deg": 28.9986,
                    "avg_beam_efficiency_percent": 98.3847,
                    "avg_front_to_back_dB": 28.2308,
                },
                {
                    "source_file": "sample_v.ffs",
                    "polarization": "Also Wrong",
                    "points_used": 24,
                    "freq_min_GHz": 4.9,
                    "freq_max_GHz": 7.125,
                    "max_gain_dBi_in_range": 19.4470,
                    "avg_gain_dBi_in_range": 18.4582,
                    "avg_azimuth_bw_3dB_deg": 20.2901,
                    "avg_azimuth_bw_6dB_deg": 29.0035,
                    "avg_elevation_bw_3dB_deg": 20.3714,
                    "avg_elevation_bw_6dB_deg": 30.1488,
                    "avg_beam_efficiency_percent": 98.4032,
                    "avg_front_to_back_dB": 28.2327,
                },
            ]
        )
        touchstone_summary = pd.DataFrame(
            [
                {
                    "touchstone_file": "sample.s2p",
                    "port": "Port 1",
                    "points_used": 576,
                    "freq_min_GHz": 4.9,
                    "freq_max_GHz": 7.125,
                    "max_vswr_in_range": 1.9161,
                    "avg_vswr_in_range": 1.2734,
                    "avg_impedance_real_ohm": 45.4613,
                    "avg_impedance_imag_ohm": -1.2152,
                    "avg_impedance_magnitude_ohm": 46.2532,
                    "reference_impedance_ohm": 50,
                }
            ]
        )
        with pd.ExcelWriter(self.extract_workbook) as writer:
            ffs_summary.to_excel(writer, sheet_name="ffs_summary", index=False)
            touchstone_summary.to_excel(writer, sheet_name="touchstone_summary", index=False)

        replacements = build_replacements_from_workbook(self.extract_workbook)

        self.assertNotIn("Polarization", replacements)
        self.assertEqual(replacements["Gain"], "19.5 dBi")

    def test_build_datasheet_pdf_uses_myriad_font_for_myriad_template(self) -> None:
        self.assertTrue(MYRIAD_REGULAR.exists(), f"Missing test font: {MYRIAD_REGULAR}")
        self._write_template_pdf(value_fontname="MyriadPro-Regular", value_fontfile=str(MYRIAD_REGULAR))

        build_datasheet_pdf(
            output=self.output_pdf,
            template=self.template_pdf,
            extract_workbook=self.extract_workbook,
        )

        matched = {}
        with fitz.open(self.output_pdf) as doc:
            page = doc[0]
            for block in page.get_text("dict").get("blocks", []):
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        text = str(span.get("text", "")).strip()
                        if text in {
                            "19.5 dBi",
                            "98 %*",
                            "28 dB",
                            "<1.9",
                            "50 Ohm",
                            "H 20°, V 20° / H 30°, V 29°",
                            "H 20°, V 20° / H 29°, V 30°",
                        }:
                            matched[text] = str(span.get("font", ""))

        self.assertEqual(matched["19.5 dBi"], "MyriadPro-Regular")
        self.assertEqual(matched["98 %*"], "MyriadPro-Regular")
        self.assertEqual(matched["28 dB"], "MyriadPro-Regular")
        self.assertEqual(matched["<1.9"], "MyriadPro-Regular")
        self.assertEqual(matched["50 Ohm"], "MyriadPro-Regular")
        self.assertEqual(matched["H 20°, V 20° / H 30°, V 29°"], "MyriadPro-Regular")
        self.assertEqual(matched["H 20°, V 20° / H 29°, V 30°"], "MyriadPro-Regular")


if __name__ == "__main__":
    unittest.main()
