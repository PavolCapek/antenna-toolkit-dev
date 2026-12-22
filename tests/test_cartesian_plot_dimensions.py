from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree

import fitz
import matplotlib
import numpy as np
import pytest

matplotlib.use("Agg")

from plot import plot_xy as plot_workbook_xy, save_polar
from plot_vswr import plot_xy as plot_vswr_xy


@pytest.mark.export_acceptance
class CartesianPlotDimensionTests(unittest.TestCase):
    def test_default_exports_preserve_dense_samples_and_peak(self) -> None:
        x = np.arange(361)
        y = np.ones(361)
        y[180] = 2
        with tempfile.TemporaryDirectory() as tmp:
            for name, plot in (("gain", plot_workbook_xy), ("vswr", plot_vswr_xy), ("polar", save_polar)):
                with self.subTest(name=name):
                    path = Path(tmp) / f"{name}.svg"
                    if name == "polar":
                        plot(path, [{"angles": x, "series": y, "label": "H", "color": "#123456"}],
                             "Polar", export_legend=False)
                    else:
                        plot(x, [y], ["H"], str(path), y_label=name, colors=["#123456"])
                    trace, = [el for el in ElementTree.parse(path).findall(".//{*}path")
                              if "stroke: #123456" in el.get("style", "")]
                    coords = trace.attrib["d"].replace("M", " ").replace("L", " ")
                    points = np.array(coords.split(), dtype=float).reshape(-1, 2)
                    self.assertEqual(len(points), len(x))
                    if name != "polar":
                        self.assertEqual(np.count_nonzero(points[:, 1] < points[0, 1]), 1)
                        self.assertEqual(np.argmin(points[:, 1]), 180)

    def _export_ratio(self, svg_path: Path) -> float:
        with fitz.open(svg_path) as doc:
            page = doc[0]
            return page.rect.height / page.rect.width

    def test_workbook_cartesian_plot_exports_with_taller_aspect_ratio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "gain.svg"
            plot_workbook_xy(
                np.array([4.9, 5.5, 6.1, 7.2]),
                [np.array([15.8, 16.2, 16.9, 17.8])],
                ["Gain H (IEEE)"],
                str(out_path),
                y_label="Gain / dBi",
                smooth_window=1,
            )

            self.assertGreater(self._export_ratio(out_path), 0.39)

    def test_vswr_cartesian_plot_matches_taller_aspect_ratio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "vswr.svg"
            plot_vswr_xy(
                np.array([4.9, 5.5, 6.1, 7.2]),
                [np.array([1.2, 1.3, 1.5, 1.7])],
                ["VSWR Port 1"],
                str(out_path),
                y_label="VSWR",
                smooth_window=1,
            )

            self.assertGreater(self._export_ratio(out_path), 0.39)

    def test_workbook_cartesian_plot_uses_custom_figure_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "gain-custom.svg"
            plot_workbook_xy(
                np.array([4.9, 5.5, 6.1, 7.2]),
                [np.array([15.8, 16.2, 16.9, 17.8])],
                ["Gain H (IEEE)"],
                str(out_path),
                y_label="Gain / dBi",
                smooth_window=1,
                figure_width=6.0,
                figure_height=6.0,
            )

            self.assertGreater(self._export_ratio(out_path), 0.80)

    def test_vswr_cartesian_plot_uses_custom_figure_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "vswr-custom.svg"
            plot_vswr_xy(
                np.array([4.9, 5.5, 6.1, 7.2]),
                [np.array([1.2, 1.3, 1.5, 1.7])],
                ["VSWR Port 1"],
                str(out_path),
                y_label="VSWR",
                smooth_window=1,
                figure_width=6.0,
                figure_height=6.0,
            )

            self.assertGreater(self._export_ratio(out_path), 0.80)

    def test_polar_plot_uses_custom_square_figure_size(self) -> None:
        datasets = [
            {
                "angles": np.array([0, 90, 180, 270]),
                "series": np.array([0.0, -3.0, -6.0, -3.0]),
                "label": "Azimuth",
                "linestyle": "-",
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            small_path = Path(tmp) / "polar-small.svg"
            large_path = Path(tmp) / "polar-large.svg"
            save_polar(small_path, datasets, "Polar", smooth_window=1, figure_size=4.0, export_legend=False)
            save_polar(large_path, datasets, "Polar", smooth_window=1, figure_size=8.0, export_legend=False)

            with fitz.open(small_path) as small_doc, fitz.open(large_path) as large_doc:
                self.assertGreater(large_doc[0].rect.width, small_doc[0].rect.width)
                self.assertGreater(large_doc[0].rect.height, small_doc[0].rect.height)
                self.assertAlmostEqual(large_doc[0].rect.width / large_doc[0].rect.height, 1.0, delta=0.08)


if __name__ == "__main__":
    unittest.main()
