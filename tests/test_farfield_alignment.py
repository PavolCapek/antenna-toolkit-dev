from __future__ import annotations

import json
import sys
from unittest.mock import patch

import numpy as np
import pytest

import adf_export
import beamwidth_xlsx as beam
from compliance.engine import analyze_files, pattern_from_rows
from extract_data_xlsx import beam_workbook_is_fresh, compute_ffs_rows, compute_ffs_rows_from_beam_workbook
from far_field import FFSParseError, read_ffs_blocks
from farfield_alignment import prepare_alignment, reference_frequency
from netsim_boresight import measure_plane
from pipeline.stages import RADIATION_PATTERN_FILES_DIR
from test_netsim_export import write_beams


def source(path, offsets, *, dip=0., zaxis="0 0 1", flat=False):
    """Gaussian main beam with a known transverse complex polarization."""
    phi, theta = np.meshgrid(np.arange(0, 361, 5), np.arange(181), indexing="ij")
    p, t = np.radians(phi), np.radians(theta)
    x, y, z = np.sin(t) * np.cos(p), np.sin(t) * np.sin(p), np.cos(t)
    with path.open("w") as stream:
        print("// #Frequencies", len(offsets), "// zAxis", zaxis, "// xAxis", "1 0 0",
              "// Radiated/Accepted/Stimulated Power , Frequency", sep="\n", file=stream)
        for ghz in offsets:
            print("1", "1", "1", ghz * 1e9, sep="\n", file=stream)
        for az, el in offsets.values():
            axis = np.r_[np.tan(np.radians([az, el])), 1.]
            axis /= np.linalg.norm(axis)
            distance = np.degrees(np.arccos(np.clip(axis @ np.array([x, y, z]).reshape(3, -1), -1, 1)))
            db = np.zeros_like(distance) if flat else -12 * (distance / 30)**2 - dip * np.exp(-distance**2 / 6)
            amplitude = 10 ** (db.reshape(p.shape) / 20)
            et = amplitude * (np.cos(p) + .1j * np.sin(p))
            ep = amplitude * (-np.sin(p) + .1j * np.cos(p))
            print("// >> Total #phi samples, total #theta samples", "73 181", "// >> Phi, Theta",
                  sep="\n", file=stream)
            np.savetxt(stream, np.stack((phi, theta, et.real, et.imag, ep.real, ep.imag))
                       .reshape(6, -1).T, fmt="%.10g")
    return path


def center(rows, plane=0):
    power = abs(rows["etheta"])**2 + abs(rows["ephi"])**2
    g = 10 * np.log10(np.maximum(power, 1e-100))
    theta = np.unique(rows["theta"])
    angles = np.r_[-theta[:0:-1], theta]
    cut = np.r_[g[rows["phi"] == plane + 180][:0:-1], g[rows["phi"] == plane]]
    check = measure_plane(np.interp(np.arange(-90, 91), angles, cut))
    return (check.center3 + check.center6) / 2


def test_reference_uses_plot_bounds_and_lower_tie():
    samples = {4e9, 5e9, 6e9, 7e9}
    for window, expected in [([4.9, 7.2], 6), ([5, 6], 5), ([0, 6], 5), ([5, 0], 6), ([0, 0], 5)]:
        assert reference_frequency(samples, window) == expected * 1e9
    with pytest.raises(FFSParseError, match="common frequency"):
        reference_frequency(samples, [8, 9])


def test_rotated_cst_frame_and_independent_compliance_window(tmp_path):
    # This file uses local +X as forward and a different offset at each frequency.
    path = write_beams(tmp_path / "rotated.ffs", {5: 10, 6: 15})
    fields = prepare_alignment([path], [4.9, 5.1], None)
    data = dict(fields.items(path))
    assert center(data[5e9], 90) == pytest.approx(0, abs=.05)
    assert center(data[6e9], 90) == pytest.approx(5, abs=.05)
    observed = []
    analyze_files([path], alignment=fields, fmin_ghz=5.9, fmax_ghz=6.1,
                  pattern_observer=lambda path, label, pattern, *args: observed.append(pattern))
    assert len(observed) == 1
    pattern = observed[0]
    assert pattern.frequency_hz == 6e9
    assert pattern.thetas_deg[pattern.total_directivity_dbi[pattern.phis_deg == 90].argmax()] == 5


def test_common_rotation_preserves_port_offsets_squint_and_raw_cache(tmp_path):
    a = source(tmp_path / "a.ffs", {5: (1, -3), 6: (6, -3), 7: (11, -3)})
    b = source(tmp_path / "b.ffs", {6: (10, -3)})
    cache = tmp_path / "cache"
    fields = prepare_alignment([a, b], [5, 7], cache)
    rows = dict(fields.items(a))
    assert [center(r) for r in rows.values()] == pytest.approx([-7, -2, 3], abs=.08)
    assert center(dict(fields.items(b))[6e9]) == pytest.approx(2, abs=.08)
    assert center(rows[6e9], 90) == pytest.approx(0, abs=.08)
    assert center(read_ffs_blocks(a, cache)[6e9]) == pytest.approx(6, abs=.08)
    assert np.array_equal(rows[6e9]["phi"], fields.blocks[a][6e9]["phi"])
    assert np.allclose(rows[6e9]["etheta"][:181], rows[6e9]["etheta"][-181:])
    before = pattern_from_rows(a, 6e9, fields.blocks[a][6e9], "H")
    after = pattern_from_rows(a, 6e9, rows[6e9], "H")
    assert after.max_directivity_dbi == pytest.approx(before.max_directivity_dbi, abs=.05)
    assert after.co_directivity_dbi[0, 0] - after.cross_directivity_dbi[0, 0] == pytest.approx(20, abs=.1)
    weights = np.sin(np.radians(rows[6e9]["theta"]))
    weights[(rows[6e9]["phi"] == 360) | (rows[6e9]["phi"] == 0)] *= .5
    def integral(r):
        return weights @ (abs(r["etheta"])**2 + abs(r["ephi"])**2)
    assert integral(rows[6e9]) == pytest.approx(integral(fields.blocks[a][6e9]), rel=.005)


def test_centered_dip_and_ambiguous_inputs(tmp_path):
    path = source(tmp_path / "dip.ffs", {5: (0, 0)}, dip=2)
    fields = prepare_alignment([path], [0, 0], None)
    assert np.allclose(fields.rotations[path], np.eye(3), atol=1e-4)
    other = source(tmp_path / "flat.ffs", {6: (0, 0)}, flat=True)
    with pytest.raises(FFSParseError, match="common frequency"):
        prepare_alignment([path, other], [0, 0], None)
    with pytest.raises(FFSParseError, match="boundaries"):
        prepare_alignment([other], [0, 0], None)
    output = tmp_path / "previous.xlsx"
    output.write_bytes(b"previous output")
    with patch.object(sys, "argv", ["beam", str(output), str(other), "--align-boresight", "0", "0"]):
        with pytest.raises(SystemExit):
            beam.main()
    assert output.read_bytes() == b"previous output"
    bad = source(tmp_path / "bad.ffs", {6: (0, 0)}, zaxis="1 0 0")
    with pytest.raises(FFSParseError, match="perpendicular"):
        prepare_alignment([bad], [0, 0], None)

    split = read_ffs_blocks(path)
    rows = split[5e9]
    rows["etheta"][(rows["phi"] == 45) & (rows["theta"] == 50)] = 1
    with patch("farfield_alignment.read_ffs_blocks", return_value=split):
        with pytest.raises(FFSParseError, match="Competing"):
            prepare_alignment([path], [0, 0], None)


def test_workbook_exports_and_extract_agree(tmp_path):
    path = source(tmp_path / "sample_H.ffs", {5: (5, 0), 6: (10, 0)})
    output = tmp_path / "beam.xlsx"
    with patch.object(sys, "argv", ["beam", str(output), str(path), "--align-boresight", "5", "6"]):
        assert beam.main() == 0
    opts = dict(smooth=1, theta_window=8)
    assert beam_workbook_is_fresh(output, [path], **opts, align_boresight=[5, 6])
    assert not beam_workbook_is_fresh(output, [path], **opts)
    assert not beam_workbook_is_fresh(output, [path], **opts, align_boresight=[5, 7])
    fields = prepare_alignment([path], [5, 6], None)
    direct = compute_ffs_rows(path, **opts, alignment=fields)
    reused = compute_ffs_rows_from_beam_workbook(output, path)
    for row, original in zip(reused, direct, strict=True):
        assert row["azimuth_bw_3dB_deg"] == pytest.approx(30, abs=.1)
        assert row["azimuth_bw_3dB_deg"] == pytest.approx(original["azimuth_bw_3dB_deg"], abs=1e-6)
    exports = tmp_path / RADIATION_PATTERN_FILES_DIR
    ant = np.loadtxt(sorted((exports / "ant_files").glob("*.ant"))[1])
    assert np.argmax(ant[:360]) == 5
    assert ant[5] > ant[355]
    data = json.loads((exports / "netsim" / path.stem).read_text())
    assert np.argmax(data["patterns"][1]["data"][0]) == 5
    link = np.loadtxt(sorted((exports / "linkCalc").glob("*.ffs"))[1])
    assert link[link[:, 2].argmax(), :2].tolist() == [0, 5]
    assert (exports / "adf" / "beam.adf").exists()
    adf = tmp_path / "other.adf"
    with patch.object(sys, "argv", ["adf", str(adf), str(path), "--adf-model", "beam",
                                    "--align-boresight", "5", "6"]):
        assert adf_export.main() == 0
    assert adf.read_bytes() == (exports / "adf" / "beam.adf").read_bytes()
