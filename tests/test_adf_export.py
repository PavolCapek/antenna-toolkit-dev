from __future__ import annotations

import csv
import math
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import numpy as np
import pytest

import beamwidth_xlsx
import adf_export
import far_field
from adf_export import ADFSample, build_adf_document, sample_from_rows


def _read_document(document: str):
    headers, cuts = {}, []
    current = None
    for line in document.splitlines():
        cells = [cell.strip() for cell in next(csv.reader([line]))]
        if cells[0].endswith(":"):
            key, value = cells[0][:-1], ",".join(cells[1:])
            if key == "PATCUT":
                current = {"PATCUT": value, "points": []}
                cuts.append(current)
            elif key in {"POLARI", "NUPOIN", "FSTLST"}:
                current[key] = value
            else:
                headers[key] = value
        else:
            current["points"].append(tuple(float(cell) if cell else None for cell in cells))
    return headers, cuts


def _rows(polarization="H"):
    rows = []
    for phi in (0.0, 90.0, 180.0, 270.0):
        phi_rad = math.radians(phi)
        for theta in (0.0, 0.2, 1.0, 2.0, 90.0, 180.0):
            # Different levels on opposite half-planes must survive export.
            level = 0.0 if theta == 0.0 else -min(theta * (3 if phi == 0 else 6), 60)
            co = 10 ** (level / 20) * 1j
            cross = co * 10 ** (-30 / 20)
            x, y = (co, cross) if polarization == "H" else (cross, co)
            etheta = x * math.cos(phi_rad) + y * math.sin(phi_rad)
            ephi = -x * math.sin(phi_rad) + y * math.cos(phi_rad)
            rows.append((phi, theta, etheta, ephi))
    return rows


def _sample(source, frequency, polarization, angles, co, gain):
    return ADFSample(
        source=source, frequency_hz=frequency, polarization=polarization,
        angles_deg=np.asarray(angles, dtype=float),
        co_relative_db=np.asarray(co, dtype=float),
        cross_relative_db=np.asarray(co, dtype=float) - 30,
        gain_dbi=gain, azimuth_width_deg=3.2, elevation_width_deg=3.0,
    )


@pytest.mark.parametrize("polarization", ["H", "V"])
def test_native_cuts_preserve_asymmetry_subdegree_samples_and_cross_reference(polarization):
    sample = sample_from_rows(Path("unnamed.ffs"), 21.2e9, _rows(polarization), polarization)
    assert sample.polarization == polarization
    levels = dict(zip(sample.angles_deg, sample.co_relative_db))
    assert levels[-1] == pytest.approx(-6)
    assert levels[1] == pytest.approx(-3)
    assert levels[0.2] == pytest.approx(-0.6)
    assert sample.cross_relative_db - sample.co_relative_db == pytest.approx(-30)
    assert sample.angles_deg[[0, -1]].tolist() == [-180, 180]


def test_envelope_uses_worst_frequency_on_union_grid_and_directivity_headers():
    samples = [
        _sample("h", 21.2e9, "H", [-180, -0.2, 0, 0.2, 180], [-60, -3, 0, -5, -60], 35.6),
        _sample("h", 23.6e9, "H", [-180, -1, 0, 1, 180], [-70, -4, 0, -4, -70], 36.0),
        _sample("v", 21.2e9, "V", [-180, 0, 180], [-65, 0, -65], 35.2),
        _sample("v", 23.6e9, "V", [-180, 0, 180], [-67, 0, -67], 35.8),
    ]
    document = build_adf_document(samples, model="Example", manufacturer="Maker", data_date="20260930")
    headers, cuts = _read_document(document)
    assert headers["GUNITS"] == "DBI/DBR"
    assert float(headers["LWGAIN"]) == 35.2
    assert float(headers["MDGAIN"]) == 35.2  # nearest mid-band sample; conservative port gain
    assert float(headers["HGGAIN"]) == 35.8
    assert float(headers["LOWFRQ"]) == 21200
    assert float(headers["HGHFRQ"]) == 23600
    assert (headers["PATTYP"], headers["NOFREQ"], headers["PATFRE"]) == ("ENVELOPE", "-1.00", "")
    assert headers["NUMCUT"] == "4"
    assert [cut["POLARI"] for cut in cuts] == ["H/H", "H/V", "V/V", "V/H"]
    h_co = {angle: level for angle, level, _phase in cuts[0]["points"]}
    h_cross = {angle: level for angle, level, _phase in cuts[1]["points"]}
    assert h_co[-0.2] == -0.8  # second frequency dominates here
    assert h_co[-180] == -60  # first frequency dominates here
    assert h_cross[0] == -30
    for cut in cuts:
        assert cut["PATCUT"] == "AZ"
        assert int(cut["NUPOIN"]) == len(cut["points"])
        angles = [point[0] for point in cut["points"]]
        assert all(a < b for a, b in zip(angles, angles[1:]))
        assert cut["FSTLST"] == "-180.000,180.000"
        assert all(point[2] is None for point in cut["points"])
    assert headers["ENDFIL"] == "EOF"
    assert document.endswith("ENDFIL:,EOF\r\n")
    assert document.count("\n") == document.count("\r\n")


def test_missing_azimuth_planes_are_interpolated_periodically_without_copying_a_side():
    rows = []
    for phi, slope in ((45, 3), (135, 9), (225, 6), (315, 12)):
        radians = math.radians(phi)
        for theta in (0, 1, 180):
            co = 10 ** (-min(theta * slope, 60) / 20)
            cross = co * 0.1
            rows.append((phi, theta, complex(co * math.cos(radians) + cross * math.sin(radians)),
                         complex(-co * math.sin(radians) + cross * math.cos(radians))))
    sample = sample_from_rows(Path("antenna_H.ffs"), 5e9, rows)
    co = dict(zip(sample.angles_deg, sample.co_relative_db))
    cross = dict(zip(sample.angles_deg, sample.cross_relative_db))
    assert co[1] == pytest.approx(-7.5)
    assert co[-1] == pytest.approx(-7.5)
    assert cross[1] == pytest.approx(-27.5)
    assert math.isnan(sample.azimuth_width_deg)


@pytest.mark.parametrize("fmin,fmax,low,high,level", [
    (5.0, 6.0, 5.0, 6.0, -20.0),
    (0.0, 5.0, 4.0, 5.0, -10.0),
    (6.0, 0.0, 6.0, 7.0, -2.0),
    (0.0, 0.0, 4.0, 7.0, -2.0),
])
def test_frequency_bounds_filter_envelope_and_gain_headers_inclusively(fmin, fmax, low, high, level):
    samples = [_sample("h", frequency * 1e9, "H", [-180, 0, 180], [side, 0, side], frequency + 8)
               for frequency, side in ((4, -10), (5, -20), (6, -30), (7, -2))]
    headers, cuts = _read_document(build_adf_document(
        samples, model="Selected band", fmin_ghz=fmin, fmax_ghz=fmax,
    ))
    assert float(headers["LOWFRQ"]) == low * 1000
    assert float(headers["HGHFRQ"]) == high * 1000
    assert float(headers["LWGAIN"]) == low + 8
    assert float(headers["MDGAIN"]) == math.floor((low + high) / 2) + 8
    assert float(headers["HGGAIN"]) == high + 8
    assert cuts[0]["points"][0][1] == level
    assert cuts[1]["points"][0][1] == level - 30


@pytest.mark.parametrize("fmin,fmax", [(6, 5), (5, 5), (-1, 0), (0, float("nan")), (float("inf"), 0)])
def test_invalid_frequency_bounds_are_rejected(fmin, fmax):
    sample = _sample("h", 5e9, "H", [-180, 0, 180], [-60, 0, -60], 12)
    with pytest.raises(ValueError, match="ADF frequency"):
        build_adf_document([sample], model="Example", fmin_ghz=fmin, fmax_ghz=fmax)


def test_single_polarization_rounding_keeps_highest_level_and_metadata_cannot_add_records():
    sample = _sample("h", 5e9, "H", [-1, 0, 0.2001, 0.2002, 1], [-10, 0, -8, -2, -10], 12)
    headers, cuts = _read_document(build_adf_document(
        [sample], model="Example,\n!Injected", manufacturer="Manufacturer,\r\n!text"
    ))
    assert headers["NUMCUT"] == "2"
    assert headers["MODNUM"] == "Example Injected"
    assert headers["ANTMAN"] == "Manufacturer text"
    assert cuts[0]["points"][2] == (0.2, -2.0, None)


def _write_ffs(path: Path, polarization: str, frequencies=(5.0, 6.0)):
    lines = []
    for frequency in frequencies:
        lines.append(f"Frequency {frequency} GHz")
        for phi, theta, etheta, ephi in _rows(polarization):
            lines.append(f"{phi} {theta} {etheta.real} {etheta.imag} {ephi.real} {ephi.imag}")
    path.write_text("\n".join(lines), encoding="ascii")


def test_far_field_cache_preserves_rows_and_repairs_stale_or_damaged_entries(tmp_path):
    source = tmp_path / "sample_H.ffs"
    cache_dir = tmp_path / "cache"
    _write_ffs(source, "H")
    expected = far_field.read_ffs_broadband(source)
    first = far_field.read_ffs_blocks(source, cache_dir)
    assert {frequency: samples.tolist() for frequency, samples in first.items()} == expected
    entry, = cache_dir.glob("*.npz")

    with mock.patch.object(far_field, "_parse_ffs_rows", side_effect=AssertionError("expected a cache hit")):
        warm = far_field.read_ffs_blocks(source, cache_dir)
    for frequency, samples in warm.items():
        np.testing.assert_array_equal(samples, first[frequency])

    entry.write_bytes(b"corrupt cache")
    repaired = far_field.read_ffs_blocks(source, cache_dir)
    np.testing.assert_array_equal(repaired[5e9], first[5e9])
    with mock.patch.object(far_field, "CACHE_VERSION", far_field.CACHE_VERSION + 1):
        with mock.patch.object(far_field, "_parse_ffs_rows", wraps=far_field._parse_ffs_rows) as parse:
            far_field.read_ffs_blocks(source, cache_dir)
            parse.assert_called_once()

    before = source.stat()
    source.write_bytes(source.read_bytes().replace(b"Frequency 5.0", b"Frequency 5.5"))
    os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert source.stat().st_size == before.st_size
    assert set(far_field.read_ffs_blocks(source, cache_dir)) == {5.5e9, 6e9}
    source.write_text("invalid CST source", encoding="ascii")
    with pytest.raises(far_field.FFSParseError, match="no far-field frequency blocks"):
        far_field.read_ffs_blocks(source, cache_dir)


def test_far_field_cache_prunes_its_own_entries(tmp_path, monkeypatch):
    cache_dir = tmp_path / "cache"
    first, second = tmp_path / "first.ffs", tmp_path / "second.ffs"
    _write_ffs(first, "H")
    _write_ffs(second, "H")
    far_field.read_ffs_blocks(first, cache_dir)
    entry, = cache_dir.glob("*.npz")
    archived = cache_dir / "antenna-ffs-reference.npz"
    archived.write_bytes(b"keep")
    monkeypatch.setattr(far_field, "CACHE_LIMIT_BYTES", entry.stat().st_size + 1)
    far_field.read_ffs_blocks(second, cache_dir)
    assert archived.read_bytes() == b"keep"
    assert not entry.exists()
    assert len(list(cache_dir.glob("*.npz"))) == 2


def test_standalone_adf_matches_combined_export_and_preserves_beam_outputs(tmp_path, monkeypatch):
    source = tmp_path / "port1_H.ffs"
    _write_ffs(source, "H")
    workbook = tmp_path / "Example.xlsx"
    cache = tmp_path / "cache"
    options = ["--ffs-cache-dir", str(cache), "--adf-manufacturer", "Maker", "--adf-fmin", "5.9"]
    monkeypatch.setattr(sys, "argv", ["beamwidth_xlsx.py", str(workbook), str(source), *options])
    assert beamwidth_xlsx.main() == 0
    output = tmp_path / beamwidth_xlsx.RADIATION_PATTERN_FILES_DIR / "adf" / "Example.adf"
    original = output.read_bytes()
    baseline = {path: path.stat().st_mtime_ns for path in tmp_path.rglob("*")
                if path.is_file() and cache not in path.parents and path not in {output, source}}

    monkeypatch.setattr(sys, "argv", ["adf_export.py", str(output), str(source), *options])
    with mock.patch.object(far_field, "_parse_ffs_rows", side_effect=AssertionError("expected a cache hit")):
        assert adf_export.main() == 0
    assert output.read_bytes() == original

    monkeypatch.setattr(sys, "argv", ["adf_export.py", str(output), str(source), *options, "--adf-model", "Changed"])
    assert adf_export.main() == 0
    changed = output.read_bytes()
    assert changed.replace(b"MODNUM:,\tChanged", b"MODNUM:,\tExample") == original
    assert {path: path.stat().st_mtime_ns for path in baseline} == baseline

    modified = output.stat().st_mtime_ns
    monkeypatch.setattr(sys, "argv", ["adf_export.py", str(output), str(source), *options, "--adf-fmin", "9"])
    with pytest.raises(SystemExit, match="no far-field samples within"):
        adf_export.main()
    assert output.stat().st_mtime_ns == modified

    monkeypatch.setattr(sys, "argv", ["beamwidth_xlsx.py", str(workbook), str(source), "--skip-adf", *options])
    assert beamwidth_xlsx.main() == 0
    assert output.read_bytes() == changed and output.stat().st_mtime_ns == modified


@pytest.mark.parametrize("suffix", [".xlsx", ".csv"])
def test_beam_run_publishes_dual_polarization_adf_with_other_exports(tmp_path, suffix):
    horizontal, vertical = tmp_path / "port1.ffs", tmp_path / "port2.ffs"
    _write_ffs(horizontal, "H")
    _write_ffs(vertical, "V")
    output = tmp_path / f"Example{suffix}"
    radiation = tmp_path / beamwidth_xlsx.RADIATION_PATTERN_FILES_DIR
    stale = radiation / "adf" / "old.adf"
    stale.parent.mkdir(parents=True)
    stale.write_text("obsolete", encoding="ascii")
    argv = ["beamwidth_xlsx.py", str(output), str(horizontal), str(vertical),
            "--port-labels-json", '{"port1":"H","port2":"V"}',
            "--adf-manufacturer", "Maker", "--adf-model", "Antenna model",
            "--adf-fmin", "6.0", "--adf-fmax", "6.1"]
    if suffix == ".xlsx":
        completed = subprocess.run(
            [sys.executable, str(Path(beamwidth_xlsx.__file__).resolve()), *argv[1:]],
            capture_output=True, text=True, timeout=60,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
    else:
        with mock.patch.object(sys, "argv", argv):
            assert beamwidth_xlsx.main() == 0
    adf_path = radiation / "adf" / "Example.adf"
    raw = adf_path.read_bytes()
    headers, cuts = _read_document(raw.decode("ascii"))
    assert headers["ANTMAN"] == "Maker"
    assert headers["MODNUM"] == "Antenna model"
    assert float(headers["LOWFRQ"]) == float(headers["HGHFRQ"]) == 6000
    assert len(cuts) == 4
    assert raw.count(b"\n") == raw.count(b"\r\n")
    assert not stale.exists()
    assert len(list((radiation / "ant_files").glob("*.ant"))) == 4
    assert len(list((radiation / "linkCalc").glob("*.ffs"))) == 4
    assert len(list((radiation / "netsim").iterdir())) == 2
    rows = beamwidth_xlsx.compute_for_file(horizontal, 1, 8)[0]
    assert float(headers["MDGAIN"]) == pytest.approx(rows[2][17], abs=0.01)


def test_empty_frequency_selection_keeps_previously_published_outputs(tmp_path):
    source, output = tmp_path / "sample_H.ffs", tmp_path / "Example.xlsx"
    _write_ffs(source, "H")
    output.write_bytes(b"previous workbook")
    adf = tmp_path / beamwidth_xlsx.RADIATION_PATTERN_FILES_DIR / "adf" / "Example.adf"
    adf.parent.mkdir(parents=True)
    adf.write_bytes(b"previous ADF")
    with mock.patch.object(sys, "argv", [
        "beamwidth_xlsx.py", str(output), str(source), "--adf-fmin", "8", "--adf-fmax", "9",
    ]):
        with pytest.raises(SystemExit, match="no far-field samples within the selected frequency range"):
            beamwidth_xlsx.main()
    assert output.read_bytes() == b"previous workbook"
    assert adf.read_bytes() == b"previous ADF"


def test_adf_write_failure_keeps_previously_published_outputs(tmp_path):
    source, output = tmp_path / "sample_H.ffs", tmp_path / "Example.xlsx"
    _write_ffs(source, "H")
    output.write_bytes(b"previous workbook")
    adf = tmp_path / beamwidth_xlsx.RADIATION_PATTERN_FILES_DIR / "adf" / "Example.adf"
    adf.parent.mkdir(parents=True)
    adf.write_bytes(b"previous ADF")
    with (
        mock.patch.object(sys, "argv", ["beamwidth_xlsx.py", str(output), str(source)]),
        mock.patch.object(beamwidth_xlsx, "write_adf_file", side_effect=OSError("write failed")),
    ):
        with pytest.raises(OSError, match="write failed"):
            beamwidth_xlsx.main()
    assert output.read_bytes() == b"previous workbook"
    assert adf.read_bytes() == b"previous ADF"
