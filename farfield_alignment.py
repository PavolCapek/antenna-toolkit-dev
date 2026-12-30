"""One physical pointing correction for all ports and frequencies of a project."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from far_field import FFSParseError, read_ffs_blocks, sample_columns
from netsim_boresight import measure_plane
from netsim_export import field_power_grid, interpolate_netsim_gain_grid, read_source_frame


def add_alignment_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--align-boresight", nargs=2, type=float, metavar=("MIN_GHZ", "MAX_GHZ"),
        help="Align all ports at the shared plot midpoint (0 leaves a bound open).",
    )


def reference_frequency(common_hz: set[float], window: list[float]) -> float:
    low, high = window
    if not np.isfinite(window).all() or min(window) < 0 or (high and low >= high):
        raise FFSParseError("Invalid boresight plot window")
    available = [hz for hz in common_hz if hz / 1e9 >= low and (not high or hz / 1e9 <= high)]
    if not available:
        raise FFSParseError("Boresight alignment needs a common frequency in the plot window for all enabled ports")
    midpoint = ((low * 1e9 or min(available)) + (high * 1e9 or max(available))) / 2
    return min(available, key=lambda hz: (abs(hz - midpoint), hz))


def _basis(phi, theta):
    """Spherical unit vectors in Cartesian coordinates, one direction per column."""
    p, t = np.broadcast_arrays(np.radians(phi), np.radians(theta))
    cp, sp, ct, st = np.cos(p), np.sin(p), np.cos(t), np.sin(t)
    return (np.array([cp * st, sp * st, ct]),
            np.array([cp * ct, sp * ct, -st]),
            np.array([-sp, cp, np.zeros_like(p)]))


def _angles(direction):
    x, y, z = direction
    radius = np.hypot(x, y)
    phi = np.where(radius < 1e-12, 0., np.degrees(np.arctan2(y, x)) % 360.)
    return phi, np.degrees(np.arctan2(radius, z))


def _to_boresight(direction: np.ndarray) -> np.ndarray:
    """Shortest rotation onto +Z, without adding roll."""
    x, y, z = direction
    if z <= -1 + 1e-12:
        raise FFSParseError("A rear-facing beam has no unique boresight rotation")
    skew = np.array([[0., 0., -x], [0., 0., -y], [x, y, 0.]])
    return np.eye(3) + skew + (skew @ skew) / (1 + z)


def _check_grid(phis, thetas):
    gaps = np.diff(np.r_[phis, phis[0] + 360.])
    if (thetas[0] != 0 or thetas[-1] != 180 or gaps.min() < 0
            or gaps.max() > 90 or np.diff(thetas).max() > 90):
        raise FFSParseError("Boresight alignment requires full spherical coverage")


def _check_main_lobe(gain, peak):
    """Reject a second strong beam even when both principal cuts miss it."""
    # Track connected -6 dB regions on the sphere, joining all samples
    # of each pole and wrapping the phi seam.
    inside = gain >= -6
    connected = np.zeros_like(inside)
    connected[peak] = True
    while True:
        grown = connected | np.roll(connected, 1, axis=0) | np.roll(connected, -1, axis=0)
        grown[:, 1:] |= connected[:, :-1]
        grown[:, :-1] |= connected[:, 1:]
        for pole in (0, -1):
            if connected[:, pole].any():
                grown[:, pole] = True
        grown &= inside
        if np.array_equal(grown, connected):
            break
        connected = grown
    if np.any((gain >= -3) & ~connected):
        raise FFSParseError("Competing main beams separated by a -6 dB gap")


def _beam_center(path, hz, rows, frame):
    phis, thetas, power, peak, _ = field_power_grid(path, hz, sample_columns(rows))
    _check_grid(phis, thetas)
    gain = 10 * np.log10(np.maximum(power / peak, 1e-300))
    i, j = np.unravel_index(power.argmax(), power.shape)
    _check_main_lobe(gain, (i, j))
    direction = frame @ _basis(phis[i], thetas[j])[0]
    # Start at the dominant lobe, then repeat through the measured center. This
    # also handles a tilted, narrow beam which misses both original plane cuts.
    angle = np.radians(np.arange(-90., 91.))
    s, c, zero = np.sin(angle), np.cos(angle), np.zeros_like(angle)
    cuts = np.hstack((np.array([s, zero, c]), np.array([zero, s, c])))
    for _ in range(10):
        correction = _to_boresight(direction)
        local = correction @ frame
        coordinates = _angles(local.T @ cuts)
        sampled = interpolate_netsim_gain_grid(phis, thetas, gain, coordinates)
        offsets = []
        for name, cut in zip(("azimuth", "elevation"), np.split(sampled, 2)):
            plane = measure_plane(cut)
            if plane.ambiguous or cut.max() < -3:
                raise FFSParseError(f"Ambiguous main beam in {name}")
            if plane.center3 is None or plane.center6 is None:
                raise FFSParseError(f"Missing -3 or -6 dB beam boundaries in {name}")
            offsets.append((plane.center3 + plane.center6) / 2)
        if max(map(abs, offsets)) < 0.01:
            i, j = np.nonzero(gain >= -3)
            if np.any((local @ _basis(phis[i], thetas[j])[0])[2] <= 0):
                raise FFSParseError("Competing half-power lobe outside the forward hemisphere")
            return direction
        step = np.r_[np.tan(np.radians(offsets)), 1.]
        direction = correction.T @ (step / np.linalg.norm(step))
    raise FFSParseError("Main-beam center did not converge")


def _rotate(rows, rotation):
    """Inverse-map the original grid and rotate the vector field into its new basis."""
    phi, theta, et, ep = sample_columns(rows)
    phis, thetas = np.unique(phi), np.unique(theta)
    _check_grid(phis, thetas)
    if np.allclose(rotation, np.eye(3), atol=1e-12):
        return rows
    radial, polar, azimuthal = _basis(phi, theta)
    src_phi, src_theta = _angles(rotation.T @ radial)
    order = np.lexsort((theta, phi))
    # Cartesian interpolation avoids mixing different spherical bases at a pole.
    field = (polar * et + azimuthal * ep)[:, order].reshape(3, len(phis), len(thetas))
    power = (abs(et)**2 + abs(ep)**2)[order].reshape(len(phis), len(thetas))
    # Remove a duplicate meridian and wrap the last cell through 360 degrees.
    if phis[-1] == phis[0] + 360:
        phis = phis[:-1]
    src_phi = (src_phi - phis[0]) % 360 + phis[0]
    extended = np.r_[phis, phis[0] + 360.]
    i = np.searchsorted(extended, src_phi, side="right").clip(1, len(phis))
    j = np.searchsorted(thetas, src_theta).clip(1, len(thetas) - 1)
    u = (src_phi - extended[i - 1]) / (extended[i] - extended[i - 1])
    v = (src_theta - thetas[j - 1]) / (thetas[j] - thetas[j - 1])
    right = i % len(phis)

    def interpolate(grid):
        left_value = (1 - v) * grid[..., i - 1, j - 1] + v * grid[..., i - 1, j]
        right_value = (1 - v) * grid[..., right, j - 1] + v * grid[..., right, j]
        return (1 - u) * left_value + u * right_value

    vector = rotation @ interpolate(field)
    out_t = np.sum(polar * vector, axis=0)
    out_p = np.sum(azimuthal * vector, axis=0)
    # Interpolate total power separately so phase changes between adjacent
    # samples cannot create artificial gain loss in the resampled pattern.
    expected = interpolate(power)
    actual = abs(out_t)**2 + abs(out_p)**2
    if np.any((actual == 0) & (expected > 0)):
        raise FFSParseError("Cannot interpolate polarization at a field cancellation")
    scale = np.sqrt(np.divide(expected, actual, out=np.zeros_like(actual), where=actual > 0))
    result = rows.copy()
    result["etheta"], result["ephi"] = out_t * scale, out_p * scale
    return result


@dataclass
class AlignedFields:
    blocks: dict[Path, dict[float, np.ndarray]]
    rotations: dict[Path, np.ndarray]
    description: str

    def items(self, path: Path):
        for hz, rows in sorted(self.blocks[path].items()):
            try:
                yield hz, _rotate(rows, self.rotations[path])
            except FFSParseError as exc:
                raise FFSParseError(f"{path.name} at {hz / 1e9:g} GHz: {exc}") from exc


def prepare_alignment(paths: list[Path], window: list[float] | None, cache_dir: Path | None) -> AlignedFields | None:
    if window is None or not paths:
        return None
    if len({path.resolve() for path in paths}) != len(paths):
        raise FFSParseError("The same FFS input was selected more than once")
    blocks = {path: read_ffs_blocks(path, cache_dir) for path in paths}
    hz = reference_frequency(set.intersection(*(set(data) for data in blocks.values())), window)
    frames, centers = {}, []
    details = [f"Boresight alignment at {hz / 1e9:.10g} GHz (mean -3/-6 dB centers)"]
    for path in paths:
        try:
            frames[path] = read_source_frame(path)
            center = _beam_center(path, hz, blocks[path][hz], frames[path])
        except FFSParseError as exc:
            raise FFSParseError(f"{path.name} at {hz / 1e9:g} GHz: {exc}") from exc
        centers.append(center)
        az, el = np.degrees(np.arctan2(center[:2], center[2]))
        details.append(f"{path.name} az {az:+.3f} deg, el {el:+.3f} deg")
    mean = np.mean(centers, axis=0)
    if np.linalg.norm(mean) < 1e-9 or np.any(np.asarray(centers) @ mean <= 0):
        raise FFSParseError("Enabled ports have incompatible beam directions")
    mean /= np.linalg.norm(mean)
    correction = _to_boresight(mean)
    az, el = np.degrees(np.arctan2(mean[:2], mean[2]))
    details.append(f"Shared correction az {-az:+.3f} deg, el {-el:+.3f} deg onto +Z")
    description = ". ".join(details)
    print(description)
    return AlignedFields(blocks, {p: correction @ frames[p] for p in paths}, description)
