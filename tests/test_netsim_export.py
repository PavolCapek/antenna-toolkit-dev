from __future__ import annotations

import json
import math
import uuid
from unittest.mock import patch

import numpy as np
import pytest

import netsim_export as netsim
from netsim_boresight import Alignment, assess_boresight, measure_plane


def beam_grid(az=0., el=0., width=30., height=30., dip=0.):
    a = (np.arange(361)[:, None] + 180) % 360 - 180 - az
    e = 90 - np.arange(181)[None, :] - el
    return -12 * ((a / width) ** 2 + (e / height) ** 2) - dip * np.exp(-(a*a + e*e) / 5)


def write_beams(path, offsets, *, dip=0.):
    """Write known azimuth shifts in the calculator frame at 5° spacing."""
    lines = [
        "// #Frequencies", str(len(offsets)), "// zAxis", "-1 0 0", "// xAxis", "0 0 1",
        "// Radiated/Accepted/Stimulated Power , Frequency",
    ]
    for ghz in offsets:
        lines.extend(["1", "1", "1", str(ghz * 1e9)])
    for offset in offsets.values():
        grid = beam_grid(az=offset, dip=dip)
        lines.extend(["// >> Total #phi samples, total #theta samples", "73 37", "// >> Phi, Theta"])
        for phi in range(0, 361, 5):
            for theta in range(0, 181, 5):
                field = math.sqrt(30) * 10 ** (grid[phi, theta] / 20)
                lines.append(f"{phi} {theta} 0 0 0 {field}")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def write_source(path, losses, *, x="1 0 0", z="0 0 1"):
    """CST grid with a known +Z loss and distinct values on all six axes."""
    lines = [
        "// #Frequencies", str(len(losses)), "// zAxis", z, "// xAxis", x,
        "// Radiated/Accepted/Stimulated Power , Frequency",
    ]
    for ghz in losses:
        lines.extend(["1", "1", "1", str(ghz * 1e9)])
    for loss in losses.values():
        lines.extend(["// >> Total #phi samples, total #theta samples", "5 3", "// >> Phi, Theta"])
        for phi in range(0, 361, 90):
            for theta, db in [(0, -loss), (90, -(phi % 360) / 90), (180, -10)]:
                field = math.sqrt(30) * 10 ** (db / 20)
                lines.append(f"{phi} {theta} 0 0 0 {field}")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def export(path, low=0, high=0, cancelled=lambda: False):
    return netsim.export_file(
        path, path.parent / "out", path.stem, low, high, path.parent / "cache", cancelled,
    )


def test_rotation_seam_squint_and_inclusive_frequency_limits(tmp_path):
    path = write_source(tmp_path / "sample.ffs", {4: 2, 5: 0.5, 5.5: 0.25, 6: 1})
    result = export(path, 5, 5.5)
    assert result.status == "Exported"
    assert result.axes == "Converted"
    assert result.max_loss_db == pytest.approx(0.5)
    assert list((tmp_path / "out").iterdir()) == [tmp_path / "out" / "sample"]
    output = tmp_path / "out" / "sample"
    payload = json.loads(output.read_text())
    assert payload["name"] == "sample"
    uuid.UUID(payload["id"])
    assert [p["frequency"] for p in payload["patterns"]] == [5000, 5500]
    grid = np.array(payload["patterns"][0]["data"])
    assert grid.shape == (361, 181)
    assert np.array_equal(grid[0], grid[360])
    # Target +X, +Y, -X, -Y, +Z, -Z correspond to world +Z, +Y, -Z, -Y, -X, +X.
    assert grid[[0, 90, 180, 270, 0, 0], [90, 90, 90, 90, 0, 180]] == pytest.approx(
        [-0.5, -1, -10, -3, -2, 0], abs=1e-10
    )
    assert grid[45, 90] == pytest.approx(-0.75)
    assert grid[315, 90] == pytest.approx(-1.75)
    assert export(path, 5.5, 5.5).status == "Exported"
    rerun = json.loads(output.read_text())
    assert rerun["id"] == payload["id"]
    assert rerun["patterns"] == payload["patterns"][1:]


def test_matching_frame_does_not_rotate_twice(tmp_path):
    path = write_source(tmp_path / "aligned.ffs", {5: 1, 6: 1}, x="0 0 1", z="-1 0 0")
    result = export(path, 6, 0)
    assert result.axes == "Matched" and result.frequencies_ghz == (6,)
    grid = json.loads((tmp_path / "out" / "aligned").read_text())["patterns"][0]["data"]
    assert grid[0][90] == pytest.approx(0)
    assert grid[0][0] == pytest.approx(-1)
    assert grid[0][180] == pytest.approx(-10)
    assert export(path, 0, 5).frequencies_ghz == (5,)


def test_rotated_source_x_reference_changes_transverse_directions(tmp_path):
    path = write_source(tmp_path / "rolled.ffs", {5: 0}, x="0 -1 0")
    assert export(path).status == "Exported"
    grid = json.loads((tmp_path / "out" / "rolled").read_text())["patterns"][0]["data"]
    assert grid[90][90] == pytest.approx(-2)
    assert grid[270][90] == pytest.approx(0)
    assert grid[0][0] == pytest.approx(-3)


def test_oblique_frame_interpolates_across_the_source_phi_seam(tmp_path):
    # World +Z falls at source phi 315, theta 45, between four grid points.
    path = write_source(
        tmp_path / "tilted.ffs", {5: 0}, x="0.5 0.70710678 0.5", z="-0.70710678 0 0.70710678",
    )
    phi, theta = netsim.target_in_source(netsim.read_source_frame(path))
    assert phi[0, 90] == pytest.approx(315)
    assert theta[0, 90] == pytest.approx(45)
    result = export(path)
    assert result.status == "Exported"
    assert result.alignment == Alignment.REVIEW
    assert result.max_loss_db == pytest.approx(0.75)


@pytest.mark.parametrize("x", ["", "0 0 0", "nan 0 0", "0 0 -1", "1 bad 0", "1 0", "2 0 0"])
def test_invalid_axes_do_not_publish(tmp_path, x):
    path = write_source(tmp_path / "bad.ffs", {5: 0}, x=x)
    result = export(path)
    assert result.status == "Skipped" and result.axes == "Invalid"
    assert not (tmp_path / "out").exists()


def test_no_overlap_and_all_bad_frequencies_preserve_previous_file(tmp_path):
    path = write_beams(tmp_path / "beam.ffs", {5: 5, 6: 0, 7: -10})
    centered = export(path, 6, 6)
    assert centered.status == "Exported"
    assert centered.alignment == Alignment.ALIGNED
    output = tmp_path / "out" / "beam"
    old = output.read_bytes()
    result = export(path)
    assert result.status == "Skipped"
    assert result.alignment == Alignment.MISALIGNED
    assert "5 GHz" in result.detail and "7 GHz" in result.detail
    assert "6 GHz" not in result.detail
    assert result.max_loss_db == pytest.approx(12 / 9)
    assert export(path, 8).detail == "No frequencies in range"
    assert export(path, 7, 5).status == "Skipped"
    assert output.read_bytes() == old


@pytest.mark.parametrize("width,limit", [(6, 1), (20, 1), (30, 1.5), (90, 4.5), (110, 5)])
def test_adaptive_limits_and_interpolated_crossings(width, limit):
    # Flat top with linear skirts crossing −3 dB at half the specified width.
    cut = np.minimum(0., 3 - 12 * np.abs(np.arange(-90, 91) - limit) / width)
    plane = measure_plane(cut)
    assert plane.tolerance == pytest.approx(limit)
    assert plane.center3 == pytest.approx(limit)
    assert plane.center6 == pytest.approx(limit)
    assert plane.alignment == Alignment.ALIGNED


@pytest.mark.parametrize("dip,expected", [(1.5, Alignment.ALIGNED), (4.5, Alignment.REVIEW)])
def test_centered_horn_with_local_minimum_and_split_half_power_contour(dip, expected):
    grid = beam_grid(width=90, height=70, dip=dip)
    check = assess_boresight(grid, grid.max())
    assert check.loss_db > 0.5
    assert check.alignment == expected
    for plane in (check.azimuth, check.elevation):
        assert plane.center3 == pytest.approx(0)
        assert plane.center6 == pytest.approx(0)
        assert plane.ambiguous == (dip > 3)


@pytest.mark.parametrize("difference,expected", [(0.1, Alignment.ALIGNED), (0.6, Alignment.REVIEW)])
def test_centered_dip_checks_opposite_gains_even_off_the_principal_cuts(difference, expected):
    grid = beam_grid(dip=1.5)
    grid[3, 86] -= difference
    check = assess_boresight(grid, grid.max())
    assert check.azimuth.alignment == check.elevation.alignment == Alignment.ALIGNED
    assert check.alignment == expected


def test_symmetric_cuts_do_not_hide_a_missing_peak_or_separate_diagonal_lobes():
    grid = beam_grid()
    assert assess_boresight(grid, grid.max() + 1).alignment == Alignment.REVIEW
    grid[20, 70] = grid[340, 110] = 4
    check = assess_boresight(grid, grid.max())
    assert check.azimuth.alignment == check.elevation.alignment == Alignment.ALIGNED
    assert check.alignment == Alignment.REVIEW


def test_centered_dip_exports_unchanged_as_aligned(tmp_path):
    path = write_beams(tmp_path / "horn.ffs", {5: 0}, dip=2)
    result = export(path)
    assert result.status == "Exported" and result.alignment == Alignment.ALIGNED
    check = result.assessments[5]
    assert result.max_loss_db == check.loss_db > 0.5
    assert check.azimuth.alignment == check.elevation.alignment == Alignment.ALIGNED
    grid = np.array(json.loads((tmp_path / "out" / "horn").read_text())["patterns"][0]["data"])
    assert grid[0, 90] == pytest.approx(-2)
    assert grid[0, 90] < grid[355, 90] == pytest.approx(grid[5, 90])


@pytest.mark.parametrize("az,el", [(4, 0), (0, -4), (-3, 3)])
def test_both_centers_shift_even_with_low_gain_loss(az, el):
    grid = beam_grid(az, el)
    check = assess_boresight(grid, grid.max())
    assert check.loss_db < 0.5
    assert check.alignment == Alignment.MISALIGNED
    assert check.azimuth.center3 == pytest.approx(az)
    assert check.elevation.center6 == pytest.approx(el)


def test_disagreement_missing_boundaries_and_competing_lobes_need_review():
    angles = np.arange(-90, 91)
    asymmetric = np.interp(angles, [-90, -20, -15, 0, 15, 30, 90], [-35, -6, -3, 0, -3, -6, -35])
    plane = measure_plane(asymmetric)
    assert plane.center3 == 0 and plane.center6 == 5
    assert plane.alignment == Alignment.REVIEW
    assert measure_plane(np.zeros(181)).alignment == Alignment.REVIEW
    split = -0.5 * (np.abs(angles) - 15) ** 2
    assert measure_plane(split).alignment == Alignment.REVIEW


def test_dominant_rear_or_diagonal_beam_cannot_hide_behind_centered_sidelobe():
    centered = beam_grid() - 10
    for main in (np.roll(beam_grid(), 180, axis=0), beam_grid(az=45, el=40, width=12, height=12)):
        grid = np.maximum(main, centered)
        check = assess_boresight(grid, grid.max())
        assert check.azimuth.alignment == check.elevation.alignment == Alignment.ALIGNED
        assert check.alignment == Alignment.MISALIGNED


def test_comparable_front_and_rear_lobes_need_review():
    grid = np.maximum(beam_grid(), np.roll(beam_grid(), 180, axis=0) - 1)
    assert assess_boresight(grid, grid.max()).alignment == Alignment.REVIEW


def test_cancel_and_write_error_leave_no_partial_file(tmp_path):
    path = write_source(tmp_path / "beam.ffs", {5: 0})
    assert export(path).status == "Exported"
    output = tmp_path / "out" / "beam"
    previous = output.read_bytes()
    with patch.object(netsim, "write_netsim_file", wraps=netsim.write_netsim_file) as writer:
        assert export(path, cancelled=lambda: writer.called).status == "Cancelled"
    with patch.object(netsim, "write_netsim_file", side_effect=OSError("Locked")):
        assert export(path).status == "Failed"
    assert output.read_bytes() == previous
    assert list(output.parent.iterdir()) == [output]
    output.write_bytes(b"Unrelated file")
    assert export(path).status == "Skipped"
    assert output.read_bytes() == b"Unrelated file"


def test_duplicate_basenames_are_stable_and_distinct(tmp_path):
    paths = [tmp_path / "a" / "same.ffs", tmp_path / "b" / "Same.ffs", tmp_path / "single.ffs"]
    names = netsim.batch_names(paths)
    assert names == netsim.batch_names(paths[::-1])[::-1]
    assert len({name.casefold() for name in names}) == 3
    assert names[2] == "single"
    collision = tmp_path / f"{names[0]}.ffs"
    assert len(set(netsim.batch_names(paths + [collision]))) == 4
