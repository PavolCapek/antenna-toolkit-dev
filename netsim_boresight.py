"""Assess pointing on a NetSim phi-by-theta gain grid without changing the pattern."""
from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

import numpy as np


MIN_TOLERANCE_DEG = 1.0
MAX_TOLERANCE_DEG = 5.0
REVIEW_LOSS_DB = 0.5


class Alignment(IntEnum):
    ALIGNED = 1
    REVIEW = 2
    MISALIGNED = 3

    @property
    def label(self) -> str:
        return self.name.title()


@dataclass(frozen=True)
class Plane:
    center3: float | None = None
    center6: float | None = None
    tolerance: float | None = None
    ambiguous: bool = False

    @property
    def alignment(self) -> Alignment:
        if self.ambiguous or self.center3 is None or self.center6 is None or self.tolerance is None:
            return Alignment.REVIEW
        limit = self.tolerance + 1e-9
        if min(self.center3, self.center6) > limit or max(self.center3, self.center6) < -limit:
            return Alignment.MISALIGNED
        if max(abs(self.center3), abs(self.center6)) > limit:
            return Alignment.REVIEW
        return Alignment.ALIGNED

    def summary(self) -> str:
        def angle(value):
            return "unavailable" if value is None else f"{value:+.2f}°"

        limit = "" if self.tolerance is None else f", tolerance ±{self.tolerance:.2f}°"
        note = ", split beam" if self.ambiguous else ""
        return f"−3 dB {angle(self.center3)}, −6 dB {angle(self.center6)}{limit}{note}"


def _bounds(cut: np.ndarray, first: int, last: int, level: float) -> tuple[float, float] | None:
    """Interpolate the outer crossings on a signed −90° to +90° cut sampled at 1°."""
    if first == 0 or last == len(cut) - 1:
        return None

    def crossing(inside, outside):
        fraction = (cut[inside] - level) / (cut[inside] - cut[outside])
        return inside - 90 + (outside - inside) * fraction

    return crossing(first, first - 1), crossing(last, last + 1)


def measure_plane(gain: np.ndarray) -> Plane:
    """Use the dominant −6 dB interval to exclude sidelobes from both widths."""
    cut = gain - np.max(gain)
    peak = int(np.argmax(cut))
    below = np.flatnonzero(cut < -6)
    left = below[below < peak]
    right = below[below > peak]
    start = int(left[-1] + 1) if left.size else 0
    end = int(right[0] - 1) if right.size else len(cut) - 1
    # Two distinct, similarly strong lobes have no unique pointing direction.
    competing = np.any(cut[:start] >= -3) or np.any(cut[end + 1:] >= -3)
    half = np.flatnonzero(cut[start:end + 1] >= -3) + start
    split = np.any(np.diff(half) > 1)
    bounds3 = _bounds(cut, half[0], half[-1], -3)
    bounds6 = _bounds(cut, start, end, -6)
    tolerance = None
    if bounds3 is not None:
        tolerance = min(MAX_TOLERANCE_DEG, max(MIN_TOLERANCE_DEG, 0.05 * (bounds3[1] - bounds3[0])))
    return Plane(
        sum(bounds3) / 2 if bounds3 else None,
        sum(bounds6) / 2 if bounds6 else None,
        tolerance, bool(competing or split),
    )


@dataclass(frozen=True)
class Assessment:
    alignment: Alignment
    azimuth: Plane
    elevation: Plane
    loss_db: float
    reason: str

    def summary(self) -> str:
        return (
            f"{self.alignment.label} — {self.reason}. Forward loss {self.loss_db:.3f} dB. "
            f"Azimuth ({self.azimuth.summary()}). Elevation ({self.elevation.summary()})."
        )


def assess_boresight(grid: np.ndarray, native_peak_db: float) -> Assessment:
    """Compare beam centers to +X′ (phi 0°, theta 90°) in the converted frame."""
    azimuth = measure_plane(grid[np.arange(-90, 91) % 360, 90])
    elevation = measure_plane(grid[0, ::-1])
    loss = max(0., native_peak_db - grid[0, 90])
    alignment = max(azimuth.alignment, elevation.alignment)

    # A centered sidelobe can appear in both cuts while the main beam misses both.
    # Check the whole half-power region, excluding the duplicate 360° meridian.
    grid_peak = np.max(grid[:360])
    phi, theta = np.nonzero(grid[:360] >= grid_peak - 3)
    az = (phi + 180) % 360 - 180
    el = 90 - theta
    forward = (np.abs(az) <= 90) & (np.abs(el) < 90)
    one_sided = any(
        np.all(axis[forward] > MAX_TOLERANCE_DEG) or np.all(axis[forward] < -MAX_TOLERANCE_DEG)
        for axis in (az, el)
    )
    if not np.any(forward) or one_sided:
        alignment = Alignment.MISALIGNED
        reason = "The dominant beam lies outside the forward region"
    elif alignment == Alignment.MISALIGNED:
        reason = "Both beam centers exceed tolerance in the same direction"
    elif azimuth.ambiguous or elevation.ambiguous or not np.all(forward):
        alignment = Alignment.REVIEW
        reason = "The half-power region is split or extends beyond the forward hemisphere"
    elif azimuth.center6 is None or elevation.center6 is None:
        reason = "A beam boundary is missing from the forward cuts"
    elif alignment == Alignment.REVIEW:
        reason = "The two beam centers disagree on pointing"
    elif loss > REVIEW_LOSS_DB + 1e-9:
        # Compare (az, el) with (-az, -el) across the entire half-power region.
        opposite = grid[(-phi) % 360, 180 - theta]
        imbalance = np.max(np.abs(grid[phi, theta] - opposite))
        if grid[0, 90] < grid_peak - 3:
            alignment = Alignment.REVIEW
            reason = "Boresight is outside the half-power region"
        elif native_peak_db - grid_peak > REVIEW_LOSS_DB + 1e-9:
            alignment = Alignment.REVIEW
            reason = f"The converted peak is {native_peak_db - grid_peak:.3f} dB below the source peak"
        elif imbalance > REVIEW_LOSS_DB + 1e-9:
            alignment = Alignment.REVIEW
            reason = f"Opposite points in the main beam differ by up to {imbalance:.3f} dB"
        else:
            reason = "The beam is centered with a symmetric dip at boresight"
    else:
        reason = "Both planes are centered"
    return Assessment(alignment, azimuth, elevation, loss, reason)
