from __future__ import annotations

import hashlib
import math
import os
import re
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from zipfile import BadZipFile

import numpy as np


Row = Tuple[float, float, complex, complex]
SAMPLE_DTYPE = np.dtype([("phi", "<f8"), ("theta", "<f8"), ("etheta", "<c16"), ("ephi", "<c16")])
# Advance this version when the CST parser or its validation rules change.
CACHE_VERSION = 1
CACHE_LIMIT_BYTES = 1024 ** 3
_CACHE_NAME = re.compile(r"antenna-ffs-[0-9a-f]{64}\.npz")


class FFSParseError(ValueError):
    pass


_FREQ_RE_FALLBACK = re.compile(r"(?i)freq[^0-9]*([0-9.eE+-]+)\s*([GMk]?Hz)?")


def _unit_to_hz(u: Optional[str]) -> float:
    if not u:
        return 1.0
    u = u.strip().lower()
    if u == 'hz':
        return 1.0
    if u == 'khz':
        return 1e3
    if u == 'mhz':
        return 1e6
    if u == 'ghz':
        return 1e9
    return 1.0


def _read_ffs_broadband_unvalidated(path: Path, freq_regex: Optional[str] = None) -> Dict[float, List[Row]]:
    """Parse a CST .ffs file into {freq_Hz: [(phi, theta, Eθ, Eφ), ...]}."""
    text = Path(path).read_text(errors='ignore')
    lines = text.splitlines()

    try:
        def next_nonblank(j: int) -> int:
            while j < len(lines) and not lines[j].strip():
                j += 1
            return j
        j = next(i for i, L in enumerate(lines) if L.strip() == '// #Frequencies') + 1
        j = next_nonblank(j)
        nfreq = int(float(lines[j].strip())); j += 1
        i = next(i for i, L in enumerate(lines) if 'Radiated/Accepted/Stimulated Power' in L) + 1
        freqs_raw: List[float] = []
        for _ in range(nfreq):
            for _ in range(3):
                i = next_nonblank(i); i += 1
            i = next_nonblank(i)
            try:
                freqs_raw.append(float(lines[i].strip()))
            except ValueError:
                freqs_raw.append(float('nan'))
            i += 1
        block_hdr = '// >> Phi, Theta'
        block_indices = [k for k, L in enumerate(lines) if block_hdr in L]
        nblocks = min(len(block_indices), len(freqs_raw))
        freqs_raw, block_indices = freqs_raw[:nblocks], block_indices[:nblocks]
        by_freq: Dict[float, List[Row]] = {}
        for b, hdr_idx in enumerate(block_indices):
            m = hdr_idx - 1
            while m >= 0 and 'Total #phi samples' not in lines[m]:
                m -= 1
            m += 1
            while m < len(lines) and not lines[m].strip():
                m += 1
            dims = re.findall(r"([0-9]+)", lines[m])
            if len(dims) >= 2:
                nphi, ntheta = int(dims[0]), int(dims[1])
            else:
                nphi = ntheta = None  # type: ignore
            r = hdr_idx + 1
            rows: List[Row] = []
            while r < len(lines) and '// >>' not in lines[r]:
                parts = lines[r].split()
                if len(parts) >= 6:
                    try:
                        phi, theta, etr, eti, epr, epi = map(float, parts[:6])
                        rows.append((phi, theta, complex(etr, eti), complex(epr, epi)))
                    except ValueError:
                        pass
                r += 1
            freq_val = freqs_raw[b]
            by_freq.setdefault(freq_val, []).extend(rows)
        keys = list(by_freq.keys())
        finite = [k for k in keys if math.isfinite(k)]
        if finite and np.nanmedian(finite) < 1e6:
            by_freq = {(f * 1e9 if math.isfinite(f) else f): v for f, v in by_freq.items()}
        return by_freq
    except Exception:
        rx = re.compile(freq_regex) if freq_regex else _FREQ_RE_FALLBACK
        by_freq: Dict[float, List[Row]] = {}
        current_freq = None
        for line in lines:
            m = rx.search(line)
            if m and not re.match(r"^[0-9.eE+\-\s]+$", line):
                val = float(m.group(1)); unit = m.group(2) or ''
                current_freq = val * _unit_to_hz(unit)
                by_freq.setdefault(current_freq, [])
                continue
            parts = line.split()
            if len(parts) >= 6:
                try:
                    phi, theta, etr, eti, epr, epi = map(float, parts[:6])
                except ValueError:
                    continue
                if current_freq is None:
                    continue
                by_freq[current_freq].append((phi, theta, complex(etr, eti), complex(epr, epi)))
        return by_freq


def sample_columns(rows) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    if isinstance(rows, np.ndarray) and rows.dtype == SAMPLE_DTYPE:
        return rows["phi"], rows["theta"], rows["etheta"], rows["ephi"]
    samples = np.asarray(rows, dtype=object)
    return (
        np.asarray(samples[:, 0], dtype=float), np.asarray(samples[:, 1], dtype=float),
        np.asarray(samples[:, 2], dtype=complex), np.asarray(samples[:, 3], dtype=complex),
    )


def _validate_blocks(path: Path, blocks: dict[float, np.ndarray]) -> None:
    if not blocks:
        raise FFSParseError(f"{path.name}: no far-field frequency blocks were found")
    for frequency, samples in blocks.items():
        if not math.isfinite(frequency) or frequency <= 0:
            raise FFSParseError(f"{path.name}: frequency values must be finite and positive")
        if not samples.size:
            raise FFSParseError(f"{path.name}: frequency {frequency:g} Hz has no field samples")
        phis, thetas, etheta, ephi = sample_columns(samples)
        if not all(np.isfinite(column).all() for column in (phis, thetas, etheta, ephi)):
            raise FFSParseError(f"{path.name}: frequency {frequency:g} Hz contains non-finite samples")
        phi_axis, phi_index = np.unique(np.round(phis, 6), return_inverse=True)
        theta_axis, theta_index = np.unique(np.round(thetas, 6), return_inverse=True)
        nphi, ntheta = len(phi_axis), len(theta_axis)
        if nphi < 2 or ntheta < 2:
            raise FFSParseError(f"{path.name}: frequency {frequency:g} Hz needs at least two phi and theta samples")
        if nphi * ntheta != samples.size or np.unique(phi_index * ntheta + theta_index).size != samples.size:
            raise FFSParseError(f"{path.name}: frequency {frequency:g} Hz has an incomplete phi/theta grid")


def _parse_ffs_rows(path: Path, freq_regex: str | None) -> dict[float, list[Row]]:
    try:
        return _read_ffs_broadband_unvalidated(path, freq_regex=freq_regex)
    except OSError as exc:
        raise FFSParseError(f"{path.name}: could not read input: {exc}") from exc
    except Exception as exc:
        raise FFSParseError(f"{path.name}: could not parse CST far-field data: {exc}") from exc


def _validated_blocks(path: Path, rows: dict[float, list[Row]]) -> dict[float, np.ndarray]:
    blocks = {frequency: np.asarray(samples, dtype=SAMPLE_DTYPE) for frequency, samples in rows.items()}
    _validate_blocks(path, blocks)
    return blocks


def read_ffs_broadband(path: Path, freq_regex: str | None = None) -> dict[float, list[Row]]:
    """Return the original row tuples for callers of the legacy reader."""
    path = Path(path)
    rows = _parse_ffs_rows(path, freq_regex)
    _validated_blocks(path, rows)
    return rows


def _file_state(stat: os.stat_result) -> tuple[int, ...]:
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _source_digest(path: Path) -> tuple[str, tuple[int, ...]]:
    digest = hashlib.sha256()
    state = _file_state(path.stat())
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    _check_source_state(path, state)
    return digest.hexdigest(), state


def _check_source_state(path: Path, state: tuple[int, ...]) -> None:
    if _file_state(path.stat()) != state:
        raise FFSParseError(f"{path.name}: the source changed while it was being read. Run the stage again.")


def _load_cache(path: Path, source_digest: str) -> dict[float, np.ndarray] | None:
    try:
        with np.load(path, allow_pickle=False) as archive:
            if archive["version"].item() != CACHE_VERSION or archive["source"].item() != source_digest:
                return None
            frequencies = archive["frequencies"]
            if frequencies.ndim != 1 or frequencies.dtype != np.dtype("<f8") or not frequencies.size:
                return None
            if not np.isfinite(frequencies).all() or np.any(frequencies <= 0) or np.unique(frequencies).size != frequencies.size:
                return None
            blocks = {float(frequency): archive[f"block_{index}"] for index, frequency in enumerate(frequencies)}
            if any(samples.dtype != SAMPLE_DTYPE or samples.ndim != 1 or not samples.size for samples in blocks.values()):
                return None
    except (OSError, EOFError, KeyError, TypeError, ValueError, BadZipFile):
        return None
    with suppress(OSError):
        os.utime(path, None)
    return blocks


def _trim_cache(directory: Path, current: Path) -> None:
    entries = []
    for path in directory.glob("antenna-ffs-*.npz"):
        if not _CACHE_NAME.fullmatch(path.name):
            continue
        with suppress(OSError):
            stat = path.stat()
            entries.append((stat.st_mtime_ns, stat.st_size, path))
    size = sum(file_size for _, file_size, _ in entries)
    for _, file_size, path in sorted(entries):
        if size <= CACHE_LIMIT_BYTES:
            break
        if path != current:
            with suppress(OSError):
                path.unlink()
                size -= file_size


def _store_cache(path: Path, digest: str, blocks: dict[float, np.ndarray]) -> None:
    if sum(samples.nbytes for samples in blocks.values()) >= CACHE_LIMIT_BYTES:
        return
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # A cancelled worker can leave an interrupted cache write behind.
        cutoff = time.time() - 24 * 60 * 60
        for abandoned in path.parent.glob(".antenna-ffs-*.tmp"):
            with suppress(OSError):
                if abandoned.stat().st_mtime < cutoff:
                    abandoned.unlink()
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".antenna-ffs-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            np.savez(stream, version=CACHE_VERSION, source=digest, frequencies=np.asarray(list(blocks), dtype="<f8"),
                     **{f"block_{index}": samples for index, samples in enumerate(blocks.values())})
        temporary.replace(path)
        _trim_cache(path.parent, path)
    except OSError:
        # A cache write failure must not discard validated source data.
        pass
    finally:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)


def read_ffs_blocks(path: Path, cache_dir: Path | None = None) -> dict[float, np.ndarray]:
    """Load validated blocks as typed arrays in the original CST sample order."""
    path = Path(path).resolve()
    if cache_dir is None:
        return _validated_blocks(path, _parse_ffs_rows(path, None))
    cache_key = hashlib.sha256(os.fsencode(os.path.normcase(path))).hexdigest()
    cache_path = cache_dir / f"antenna-ffs-{cache_key}.npz"
    try:
        digest, state = _source_digest(path)
        blocks = _load_cache(cache_path, digest)
        if blocks is None:
            blocks = _validated_blocks(path, _parse_ffs_rows(path, None))
            _check_source_state(path, state)
            _store_cache(cache_path, digest, blocks)
        _check_source_state(path, state)
    except OSError as exc:
        raise FFSParseError(f"{path.name}: could not read input: {exc}") from exc
    return blocks
