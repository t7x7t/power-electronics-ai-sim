"""Read how a run package was sampled; never whether that is "enough".

``assess_sampling`` used to live in :mod:`pe_sim.spec_check`.  It moved here
because :mod:`pe_sim.summary_metrics` also needs the sampling verdict (a
ripple peak-to-peak measured below Nyquist is an alias, not a ripple) while
``spec_check`` imports ``summary_metrics`` to register the four result metrics
as acceptance providers.  Leaving the function where it was would have closed
an import cycle.  The dependency direction is one-way:

    pe_sim.sampling <- pe_sim.summary_metrics <- pe_sim.spec_check <- pe_sim.run_summary

No module here imports one of the modules to its right, and no function-local
import is used to hide a reverse edge.  ``pe_sim.spec_check`` re-exports
``assess_sampling`` so existing readers are unaffected.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

_CONFIG_SNAPSHOT = "config.snapshot.json"
_SAMPLES_JSON = "samples.json"

#: Stable reasons for an unmeasurable sampling interval.
_INTERVAL_TOO_FEW_ROWS = "fewer_than_two_samples"
_INTERVAL_TOO_FEW_TIMES = "fewer_than_two_time_values"
_INTERVAL_NO_POSITIVE_STEP = "no_positive_time_steps"

#: The one reason a switching frequency is unknown.  An averaged model records
#: no switching frequency at all, and borrowing ``control_period_s`` to
#: manufacture one would turn a missing fact into an invented one.
_NO_SWITCHING_FREQUENCY = "switching_frequency_not_recorded"

#: Reason Nyquist cannot be judged because the interval itself is unknown.
_NO_SAMPLE_INTERVAL = "sample_interval_not_measured"


def read_json_object(path: Path) -> tuple[Mapping[str, Any] | None, str | None]:
    """Read one JSON object, reporting *why* it could not be read.

    Shared by the read-side modules so a package document is never parsed two
    slightly different ways.
    """

    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "missing"
    except (OSError, UnicodeDecodeError):
        return None, "unreadable"
    try:
        document = json.loads(text)
    except json.JSONDecodeError:
        return None, "unreadable"
    if not isinstance(document, Mapping):
        return None, "not an object"
    return document, None


def read_json_array(path: Path) -> tuple[list[Any] | None, str | None]:
    """Read one JSON array, reporting *why* it could not be read."""

    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "missing"
    except (OSError, UnicodeDecodeError):
        return None, "unreadable"
    try:
        document = json.loads(text)
    except json.JSONDecodeError:
        return None, "unreadable"
    if not isinstance(document, list):
        return None, "not an array"
    return document, None


def _sample_rows(run_dir: Path) -> list[Mapping[str, Any]]:
    """Return the readable sample rows; a missing or broken file contributes none."""

    document, _problem = read_json_array(run_dir / _SAMPLES_JSON)
    if document is None:
        return []
    return [row for row in document if isinstance(row, Mapping)]


def _sample_times(rows: Sequence[Mapping[str, Any]]) -> list[float]:
    """Return the finite numeric ``time_s`` readings, in recorded order.

    A row without a usable timestamp cannot measure an interval, so it is
    skipped rather than coerced; a NaN timestamp would poison every statistic
    downstream.
    """

    times: list[float] = []
    for row in rows:
        value = row.get("time_s")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        number = float(value)
        if math.isfinite(number):
            times.append(number)
    return times


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _positive_number(value: Any) -> float | None:
    """Return a finite positive number, or ``None`` for anything else."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        return None
    return number


def _plant_config(run_dir: Path) -> Mapping[str, Any] | None:
    document, _problem = read_json_object(run_dir / _CONFIG_SNAPSHOT)
    if document is None:
        return None
    plant = document.get("plant_config")
    return plant if isinstance(plant, Mapping) else None


def _control_period(run_dir: Path) -> float | None:
    document, _problem = read_json_object(run_dir / _CONFIG_SNAPSHOT)
    if document is None:
        return None
    timebase = document.get("timebase")
    if not isinstance(timebase, Mapping):
        return None
    return _positive_number(timebase.get("control_period_s"))


def assess_sampling(run_dir: str | Path) -> dict[str, Any]:
    """Describe *how* the package was sampled; never whether that is "enough".

    Every number this section reports is a reading of the package:

    - ``sample_interval_s`` is the median of the **positive** ``time_s``
      differences.  Non-monotonic or duplicated timestamps are therefore
      excluded instead of crashing the reader, and the median keeps one stray
      jump from defining the interval;
    - ``switching_frequency_hz`` is read **only** from
      ``config.snapshot.json``'s ``plant_config["switching_frequency_hz"]``
      and must be a finite positive number.  It is never inferred from
      ``timebase.control_period_s``: an averaged model has no switching
      frequency at all, and turning the control period into one would turn a
      missing fact into an invented one;
    - ``samples_per_control_period`` is reported as a number and carries no
      verdict, because the control period says nothing about switching
      fidelity by itself.

    ``nyquist_verdict`` judges **aliasing only**.  Strict Nyquist requires the
    sampling rate to be *above* twice the highest frequency that must be
    resolved, so ``spp < 2`` fails with ``below_nyquist`` and ``spp == 2``
    fails with ``at_nyquist``: at exactly two samples per switching period the
    fundamental sits on the fold and the waveform is not recoverable, so a
    peak-to-peak measured there is not a measurement.  ``spp > 2`` passes; an
    unknown switching frequency stays ``unknown`` with
    ``switching_frequency_not_recorded``.  The commonly quoted "at least 20
    samples per switching period" is an engineering *recommendation*, which
    belongs to ``applicability`` as an advisory; this verdict does not repeat,
    upgrade, or threshold it.

    A key that cannot be computed is ``null`` next to a ``*_reason``.
    """

    directory = Path(run_dir)
    rows = _sample_rows(directory)
    times = _sample_times(rows)

    interval: float | None = None
    interval_reason: str | None = None
    if len(rows) < 2:
        interval_reason = _INTERVAL_TOO_FEW_ROWS
    elif len(times) < 2:
        interval_reason = _INTERVAL_TOO_FEW_TIMES
    else:
        steps = [
            later - earlier
            for earlier, later in zip(times, times[1:])
            if later - earlier > 0.0
        ]
        if steps:
            interval = _median(steps)
        else:
            interval_reason = _INTERVAL_NO_POSITIVE_STEP

    plant = _plant_config(directory)
    switching = (
        _positive_number(plant.get("switching_frequency_hz"))
        if plant is not None
        else None
    )
    switching_reason = None if switching is not None else _NO_SWITCHING_FREQUENCY

    samples_per_switching: float | None = None
    if switching is not None and interval is not None:
        samples_per_switching = (1.0 / switching) / interval

    control = _control_period(directory)
    samples_per_control: float | None = None
    if control is not None and interval is not None:
        samples_per_control = control / interval

    resolved_harmonics: int | None = None
    if samples_per_switching is not None:
        resolved_harmonics = max(0, math.floor(samples_per_switching / 2.0) - 1)

    if switching is None:
        nyquist_verdict, nyquist_reason = "unknown", _NO_SWITCHING_FREQUENCY
    elif interval is None:
        nyquist_verdict, nyquist_reason = "unknown", _NO_SAMPLE_INTERVAL
    elif samples_per_switching is not None and samples_per_switching <= 2.0:
        # Strict Nyquist: the rate must be *above* twice the resolved
        # frequency.  Exactly two samples per period puts the fundamental on
        # the fold, which is a different fact from being below it and is named
        # separately so a reader can tell the two apart.
        nyquist_verdict = "fail"
        nyquist_reason = (
            "at_nyquist"
            if math.isclose(samples_per_switching, 2.0, rel_tol=1e-12, abs_tol=0.0)
            else "below_nyquist"
        )
    else:
        nyquist_verdict, nyquist_reason = "pass", None

    section: dict[str, Any] = {
        "sample_count": len(rows),
        "sample_interval_s": interval,
        "sample_rate_hz": None if interval is None else 1.0 / interval,
        "switching_frequency_hz": switching,
        "samples_per_switching_period": samples_per_switching,
        "samples_per_control_period": samples_per_control,
        "resolved_harmonics_above_fundamental": resolved_harmonics,
        "nyquist_verdict": nyquist_verdict,
        "nyquist_reason": nyquist_reason,
    }
    if interval is None:
        section["sample_interval_reason"] = interval_reason
    if switching is None:
        section["switching_frequency_reason"] = switching_reason
    return section


__all__ = [
    "assess_sampling",
    "read_json_array",
    "read_json_object",
]
