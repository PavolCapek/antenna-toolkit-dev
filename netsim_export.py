"""Shared NetSim pattern conversion and independent batch exports."""
from __future__ import annotations

import json
import math
import tempfile
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from far_field import FFSParseError, read_ffs_blocks, sample_columns
from netsim_boresight import Alignment, Assessment, assess_boresight
from workbook_metadata import stable_input_id


def field_power_grid(
    ffs_path: Path, frequency_hz: float, columns: tuple[np.ndarray, ...],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, np.ndarray]:
    """Return axes, total field power and the sort order for source-row exports."""
    phis, thetas, Etheta, Ephi = columns
    uphi = np.unique(phis)
    utheta = np.unique(thetas)
    nphi, ntheta = len(uphi), len(utheta)
    if nphi * ntheta != len(phis):
        uphi = np.unique(np.round(phis, 6))
        utheta = np.unique(np.round(thetas, 6))
        nphi, ntheta = len(uphi), len(utheta)
        if nphi * ntheta != len(phis):
            raise FFSParseError(f"{ffs_path.name}: frequency {frequency_hz:g} Hz has an incomplete grid")

    order = np.lexsort((thetas, phis))
    Etheta = Etheta[order]
    Ephi = Ephi[order]

    # Always interpret values as FIELD: power proportional to |Eθ|^2 + |Eφ|^2
    P = (np.abs(Etheta) ** 2 + np.abs(Ephi) ** 2).reshape(nphi, ntheta)

    Pmax = float(np.nanmax(P))
    if not np.isfinite(Pmax) or Pmax <= 0:
        raise FFSParseError(f"{ffs_path.name}: frequency {frequency_hz:g} Hz has no positive field power")
    return uphi, utheta, P, Pmax, order


def frequency_mhz_value(frequency_hz: float) -> int | float:
    """Convert Hz to MHz, preserving exact integer-MHz samples as integers."""
    frequency_mhz = frequency_hz / 1e6
    rounded = round(frequency_mhz)
    if math.isclose(frequency_mhz, rounded, rel_tol=0.0, abs_tol=1e-9):
        return int(rounded)
    return float(frequency_mhz)


def interpolate_netsim_gain_grid(
    phis_deg: np.ndarray,
    thetas_deg: np.ndarray,
    gain_dbi: np.ndarray,
    source_angles: tuple[np.ndarray, np.ndarray] | None = None,
) -> np.ndarray:
    """Interpolate a gain grid to NetSim's phi 0..360 by theta 0..180 grid."""
    phis = np.asarray(phis_deg, dtype=float)
    thetas = np.asarray(thetas_deg, dtype=float)
    gain = np.asarray(gain_dbi, dtype=float)
    if gain.shape != (len(phis), len(thetas)):
        raise ValueError("NetSim interpolation requires a phi-by-theta gain grid")

    # Collapse the duplicate 360-degree source row onto 0 degrees and then
    # extend both ends so interpolation across the phi seam stays periodic.
    normalized_phis = np.mod(phis, 360.0)
    order = np.argsort(normalized_phis, kind="stable")
    sorted_phis = normalized_phis[order]
    _rounded_unique, first_indices = np.unique(
        np.round(sorted_phis, 9), return_index=True
    )
    base_phis = sorted_phis[first_indices]
    base_gain = gain[order[first_indices], :]
    extended_phis = np.concatenate(
        ([base_phis[-1] - 360.0], base_phis, [base_phis[0] + 360.0])
    )
    extended_gain = np.vstack((base_gain[-1, :], base_gain, base_gain[0, :]))

    if source_angles is not None:
        # Bilinear interpolation in dB directly on the native angular grid.
        phi, theta = source_angles
        i = np.searchsorted(extended_phis, phi).clip(1, len(extended_phis) - 1)
        j = np.searchsorted(thetas, theta).clip(1, len(thetas) - 1)
        u = (phi - extended_phis[i - 1]) / (extended_phis[i] - extended_phis[i - 1])
        v = (theta - thetas[j - 1]) / (thetas[j] - thetas[j - 1])
        left = (1 - v) * extended_gain[i - 1, j - 1] + v * extended_gain[i - 1, j]
        right = (1 - v) * extended_gain[i, j - 1] + v * extended_gain[i, j]
        return (1 - u) * left + u * right

    target_thetas = np.arange(181, dtype=float)
    theta_interpolated = np.vstack(
        [np.interp(target_thetas, thetas, gain_row) for gain_row in extended_gain]
    )
    target_phis = np.arange(361, dtype=float)
    result = np.empty((361, 181), dtype=float)
    for theta_index in range(181):
        result[:, theta_index] = np.interp(
            target_phis, extended_phis, theta_interpolated[:, theta_index]
        )
    return result


def netsim_pattern(
    frequency_hz: float, phis: np.ndarray, thetas: np.ndarray, power: np.ndarray,
    source_angles: tuple[np.ndarray, np.ndarray] | None = None,
) -> dict:
    # Match the native NetSim converter, independently of workbook directivity.
    gain = 10.0 * np.log10(np.maximum(power / 30.0, 1e-300))
    grid = interpolate_netsim_gain_grid(phis, thetas, gain, source_angles)
    return {"data": grid.tolist(), "frequency": frequency_mhz_value(frequency_hz)}


def retained_netsim_id(existing_paths: list[Path], *, strict: bool = False) -> str:
    """Reuse a valid UUID from current or legacy NetSim files, or create one."""
    for existing_path in existing_paths:
        try:
            payload = json.loads(existing_path.read_text(encoding="utf-8"))
            if strict and not isinstance(payload.get("patterns"), list):
                raise ValueError("Missing NetSim patterns")
            candidate = str(payload.get("id", "")).strip()
            uuid.UUID(candidate)
            return candidate
        except FileNotFoundError:
            continue
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            if strict:
                raise ValueError(f"Cannot safely replace {existing_path.name}: invalid or unreadable NetSim file") from exc
    return str(uuid.uuid4())


def write_netsim_file(
    netsim_dir: Path,
    existing_netsim_dirs: list[Path],
    name: str,
    patterns: list[dict[str, object]],
    *,
    strict: bool = False,
) -> Path:
    """Write one extensionless NetSim antenna JSON while retaining its UUID."""
    netsim_dir.mkdir(parents=True, exist_ok=True)
    out_path = netsim_dir / name
    payload = {
        "id": retained_netsim_id([directory / name for directory in existing_netsim_dirs], strict=strict),
        "name": name,
        "patterns": patterns,
    }
    with out_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent="\t", ensure_ascii=False, allow_nan=False)
    return out_path


# Columns are the calculator's x', y', z' axes (+Z, +Y, -X) in CST world coordinates.
TARGET_FRAME = np.array([[0., 0., -1.], [0., 1., 0.], [1., 0., 0.]])


def read_source_frame(path: Path) -> np.ndarray:
    axes = {}
    pending = None
    with path.open(encoding="utf-8-sig", errors="replace") as source:
        for line in source:
            text = line.strip()
            if not text:
                continue
            if text.startswith("//"):
                key = text[2:].strip().lower().rstrip(":")
                if key.startswith(("radiated/", ">>")):
                    break
                pending = key if key in ("xaxis", "zaxis") else None
            elif pending:
                try:
                    vector = np.array([float(x) for x in text.split()])
                except ValueError as exc:
                    raise FFSParseError(f"Invalid CST {pending} vector") from exc
                if vector.size != 3 or not math.isclose(np.linalg.norm(vector), 1, abs_tol=1e-6):
                    raise FFSParseError(f"CST {pending} must be a unit vector")
                axes[pending] = vector / np.linalg.norm(vector)
                pending = None
    if len(axes) != 2:
        raise FFSParseError("Missing CST xAxis or zAxis")
    x, z = axes["xaxis"], axes["zaxis"]
    if abs(x @ z) > 1e-6:
        raise FFSParseError("CST xAxis and zAxis must be perpendicular")
    y = np.cross(z, x)
    y /= np.linalg.norm(y)
    return np.column_stack((np.cross(y, z), y, z))


def target_in_source(frame: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """Map each NetSim direction back into the fixed source frame, never to the peak."""
    if np.allclose(frame, TARGET_FRAME, atol=1e-9, rtol=0):
        return None
    phi = np.deg2rad(np.arange(361) % 360)[:, None]
    theta = np.deg2rad(np.arange(181))[None, :]
    directions = np.stack(np.broadcast_arrays(
        np.cos(phi) * np.sin(theta), np.sin(phi) * np.sin(theta), np.cos(theta),
    ))
    x, y, z = np.einsum("ij,jkl->ikl", frame.T @ TARGET_FRAME, directions)
    radius = np.hypot(x, y)
    source_phi = np.where(radius < 1e-12, 0., np.degrees(np.arctan2(y, x)) % 360.)
    return source_phi, np.degrees(np.arctan2(radius, z))


def batch_names(paths: list[Path]) -> list[str]:
    """Use the workbook naming convention for same-stem files from different folders."""
    counts = Counter(path.stem.casefold() for path in paths)
    used = set(counts)
    names = []
    for path in paths:
        name = path.stem
        if counts[name.casefold()] > 1 or name.lower().endswith(".ffs"):
            base = f"{name}-{stable_input_id(path)[:8]}"
            name = base
            index = 2
            while name.casefold() in used:
                name = f"{base}-{index}"
                index += 1
            used.add(name.casefold())
        names.append(name)
    return names


@dataclass
class ExportResult:
    status: str = "Skipped"
    detail: str = ""
    axes: str = "—"
    frequencies_ghz: tuple[float, ...] = ()
    max_loss_db: float | None = None
    assessments: dict[float, Assessment] = field(default_factory=dict)

    @property
    def alignment(self) -> Alignment | None:
        return max((check.alignment for check in self.assessments.values()), default=None)

    def assessment_details(self) -> str:
        checks = sorted(self.assessments.items(), key=lambda item: -item[1].alignment)
        return "\n".join(f"{ghz:.10g} GHz  {check.summary()}" for ghz, check in checks)


def export_file(
    path: Path, folder: Path, name: str, minimum: float, maximum: float,
    cache_dir: Path, cancelled: Callable[[], bool],
) -> ExportResult:
    """Process one selected file. Publish only after every included frequency passes."""
    result = ExportResult()
    try:
        if cancelled():
            return ExportResult("Cancelled")
        if not (math.isfinite(minimum) and math.isfinite(maximum) and minimum >= 0 and maximum >= 0
                and (not maximum or minimum <= maximum)):
            raise ValueError("Invalid frequency range")
        if name in ("", ".", "..") or Path(name).name != name or name.lower().endswith(".ffs"):
            raise ValueError("Invalid output name")
        initial = path.stat()
        result.axes = "Invalid"
        angles = target_in_source(read_source_frame(path))
        result.axes = "Converted" if angles is not None else "Matched"
        blocks = read_ffs_blocks(path, cache_dir)
        current = path.stat()
        if (initial.st_mtime_ns, initial.st_size) != (current.st_mtime_ns, current.st_size):
            raise FFSParseError("The source changed while it was being read")
        selected = [hz for hz in sorted(blocks)
                    if hz / 1e9 >= minimum and (not maximum or hz / 1e9 <= maximum)]
        result.frequencies_ghz = tuple(hz / 1e9 for hz in selected)
        if not selected:
            result.detail = "No frequencies in range"
            return result
        patterns = []
        failures = []
        for hz in selected:
            if cancelled():
                return ExportResult("Cancelled")
            phis, thetas, power, peak, _ = field_power_grid(path, hz, sample_columns(blocks[hz]))
            span = phis[-1] - phis[0]
            if (thetas[0] != 0 or thetas[-1] != 180 or not 180 <= span <= 360
                    or np.max(np.diff(phis)) > 180):
                raise FFSParseError(f"Incomplete or invalid spherical grid at {hz / 1e9:g} GHz")
            pattern = netsim_pattern(hz, phis, thetas, power, angles)
            check = assess_boresight(np.asarray(pattern["data"]), 10 * math.log10(max(peak / 30., 1e-300)))
            result.assessments[hz / 1e9] = check
            result.max_loss_db = max(result.max_loss_db or 0., check.loss_db)
            if check.alignment == Alignment.MISALIGNED:
                failures.append(f"{hz / 1e9:.10g} GHz")
            patterns.append(pattern)
        if failures:
            result.detail = "Misaligned beam at " + ", ".join(failures)
            return result
        if cancelled():
            return ExportResult("Cancelled")
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder, prefix=".netsim-") as staging:
            output = write_netsim_file(Path(staging), [folder], name, patterns, strict=True)
            if cancelled():
                return ExportResult("Cancelled")
            output.replace(folder / name)
        result.status = "Exported"
        result.detail = name
    except Exception as exc:
        # Keep a bad input or locked destination from aborting the rest of the batch.
        result.status = "Skipped" if isinstance(exc, ValueError) else "Failed"
        result.detail = str(exc)
    return result
