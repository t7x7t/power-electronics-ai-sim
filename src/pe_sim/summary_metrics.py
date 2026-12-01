"""The four result metrics of one run - and the **only** place they are defined.

This module is the single source of every result formula in the project.  No
other module may copy, re-derive, or slightly re-arrange any of these
calculations: :mod:`pe_sim.spec_check` registers providers that *call* this
module, and anything that needs an overshoot, a settling time, a steady-state
error, or a ripple peak-to-peak must read it from here.

The envelope is ``pe-sim.summary-metrics.v1``.  Its discipline is the one the
rest of the read side already follows:

- **``evidence_gate`` is always ``"none"``.**  The product is **not evidence**:
  ``is_evidence`` is always ``false``, the result never upgrades an evidence
  level, and it is never written into a run package (writing would change
  ``package_sha256`` and falsify the record it describes).  ``none`` also means
  the *postprocess* qualification gate is **not relaxed**: this section is an
  extra reading, not a way around an existing gate.
- **unknown is ``null`` + ``reason``, never ``0``.**  A missing reference, a
  trace too short to settle, an unrecorded steady-state window, or a sampling
  rate that cannot resolve a ripple all produce ``null`` with a stable token.
  Substituting ``0`` would turn "I cannot tell" into "perfect", which is the
  one failure this project exists to prevent.
- **the window is reported.**  ``window`` names the exact samples the numbers
  were computed from, and the per-metric ``window``/``band``/``basis`` keys
  record the chosen convention, so a reader can recompute every number by
  hand.

The module reads; it writes nothing.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Mapping

from .inspection import inspect_run
from .sampling import assess_sampling, read_json_array, read_json_object

#: Schema tag for the envelope returned by ``pe-sim run-metrics``.
SUMMARY_METRICS_SCHEMA = "pe-sim.summary-metrics.v1"

#: Envelope version.  Only a change in the *meaning* of a key bumps it.
#: Version 2: ``settling_time_s`` is now the time of the first sample after the
#: *last* exit from the band.  Version 1 reported ``t_end - t[last_outside]``,
#: which is how long the trace has been in band *at its end* -- the opposite
#: quantity for an acceptance threshold, because it prefers the run that left
#: the band most recently.
SUMMARY_METRICS_SCHEMA_VERSION = 2

#: The gate every result metric is published under.  ``"none"`` means the
#: product is not evidence and nothing else in the pipeline is relaxed.
EVIDENCE_GATE = "none"

#: The settling band used when no other band is declared: +/- 2 %.
DEFAULT_SETTLING_BAND = 0.02

#: The four metric keys, in the fixed order this module reports them.
METRIC_KEYS: tuple[str, ...] = (
    "overshoot_pct",
    "settling_time_s",
    "steady_state_error_v",
    "ripple_pp_v",
)

#: Unit of each reported metric, matching ``spec_check.METRIC_UNITS``.
METRIC_UNIT_OF: Mapping[str, str] = {
    "overshoot_pct": "%",
    "settling_time_s": "s",
    "steady_state_error_v": "V",
    "ripple_pp_v": "V",
}

#: Reference provenance tokens.
REFERENCE_FROM_SCHEDULE = "input_schedule_last_vref"
REFERENCE_FROM_PLANT = "plant_config_default_vref"
REFERENCE_NOT_RECORDED = "reference_not_recorded"

#: Origin tokens for ``settling_time_s``.  A settling time is a duration, so it
#: must say which instant it was counted from; assuming ``t = 0`` is wrong when
#: the trace starts before the step.
SETTLED_SINCE_TRACE_START = "trace_start"
SETTLED_SINCE_SCHEDULE_STEP = "input_schedule_last_step"

#: Relative tolerance for comparing two recorded instants.
#:
#: A schedule instant and a sample timestamp arrive through different code
#: paths, so the same physical moment can differ by one unit in the last place
#: (``0.003`` against ``0.0029999999999999996``).  Comparing them exactly would
#: decide that the step comes *after* the response settled, move the origin of
#: ``settling_time_s`` back to the trace start, and inflate the number by the
#: whole lead-in.
_INSTANT_TOLERANCE = 1e-9

#: Stable reason tokens for an unmeasurable metric.
NEVER_SETTLED = "never_settled"
STEADY_STATE_WINDOW_NOT_RECORDED = "steady_state_window_not_recorded"
SAMPLED_BELOW_NYQUIST = "sampled_below_nyquist"
#: Ripple needs a verified sampling verdict; without a recorded switching
#: frequency a peak-to-peak may be an alias, so it is not a ripple.
SAMPLING_ADEQUACY_UNKNOWN = "sampling_adequacy_unknown"
#: No usable samples at all (an empty or unreadable trace).
NOT_RECORDED = "not_recorded"
#: A relative metric whose denominator would be exactly zero.
ZERO_DENOMINATOR = "zero_denominator"

_MANIFEST = "manifest.json"
_CONFIG_SNAPSHOT = "config.snapshot.json"
_SAMPLES_JSON = "samples.json"

#: The one qualification rule whose recorded window defines "steady state".
_STEADY_STATE_RULE = "qualification.steady_state"


# ---------------------------------------------------------------------------
# Recorded-value helpers
# ---------------------------------------------------------------------------


def _finite(value: Any) -> float | None:
    """Return a finite float, or ``None`` for anything that is not one."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _index(value: Any) -> int | None:
    """Return a non-negative recorded index; ``bool`` is not an index."""

    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


# ---------------------------------------------------------------------------
# Reference resolution
# ---------------------------------------------------------------------------


def _reference(config: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve the reference value in the order fixed by ``docs/72`` section 3.

    ``config.input_schedule[-1].vref`` wins; ``config.plant_config``'s
    ``default_vref_v`` is the fallback; with neither, the reference is ``null``
    and the reason says so.  A recorded reference is **not** guessed from the
    final value here - the fallback to the final value belongs to the metric
    definitions below and is recorded as ``basis``/``reference_used``.
    """

    schedule = config.get("input_schedule")
    if isinstance(schedule, list) and schedule:
        last = schedule[-1]
        if isinstance(last, Mapping):
            recorded = _finite(last.get("vref"))
            if recorded is not None:
                return {
                    "vref_v": recorded,
                    "source": REFERENCE_FROM_SCHEDULE,
                    "reason": None,
                }
    plant = config.get("plant_config")
    if isinstance(plant, Mapping):
        recorded = _finite(plant.get("default_vref_v"))
        if recorded is not None:
            return {
                "vref_v": recorded,
                "source": REFERENCE_FROM_PLANT,
                "reason": None,
            }
    return {"vref_v": None, "source": None, "reason": REFERENCE_NOT_RECORDED}


def _last_step_time(config: Mapping[str, Any], times: list[float]) -> float | None:
    """Return the last recorded schedule instant inside the trace window.

    ``input_schedule`` is the only place a step instant is recorded.  Only an
    instant inside ``[times[0], times[-1]]`` can bound a sampled response, and
    only the last of them is a candidate origin: an earlier step would measure
    a later segment.  An absent, empty or out-of-window schedule yields
    ``None``, and the settling time is then measured from the first sample.
    """

    schedule = config.get("input_schedule")
    if not isinstance(schedule, list) or not schedule or not times:
        return None
    start, end = times[0], times[-1]
    recorded: list[float] = []
    for entry in schedule:
        if not isinstance(entry, Mapping):
            continue
        instant = _finite(entry.get("time_s"))
        if instant is None:
            continue
        # The window bounds are compared with the same tolerance the origin
        # comparison uses: a schedule instant recorded one ULP outside the
        # first or last sample is the same moment, not a different one.
        if instant < start and not math.isclose(
            instant, start, rel_tol=_INSTANT_TOLERANCE, abs_tol=0.0
        ):
            continue
        if instant > end and not math.isclose(
            instant, end, rel_tol=_INSTANT_TOLERANCE, abs_tol=0.0
        ):
            continue
        recorded.append(instant)
    return max(recorded) if recorded else None


# ---------------------------------------------------------------------------
# The four formulas
# ---------------------------------------------------------------------------


def _overshoot(
    values: list[float], vref: float | None, final: float | None
) -> dict[str, Any]:
    """``(max(vout) - basis) / denominator * 100``, with the basis recorded.

    With a recorded vref the basis is the vref and the denominator is the vref
    itself, so a negative result honestly means "the trace only undershoots".
    Without one, the basis is the final value and the denominator is its
    magnitude.  Nothing is clipped and nothing is made absolute.
    """

    basis = "vref" if vref is not None else "final"
    reference = vref if vref is not None else final
    denominator = vref if vref is not None else (None if final is None else abs(final))
    entry: dict[str, Any] = {
        "value": None,
        "unit": METRIC_UNIT_OF["overshoot_pct"],
        "reason": None,
        "basis": basis,
    }
    if reference is None or not values:
        entry["reason"] = NOT_RECORDED
        return entry
    if denominator == 0.0:
        entry["reason"] = ZERO_DENOMINATOR
        return entry
    entry["value"] = (max(values) - reference) / denominator * 100.0
    return entry


def _settling_time(
    times: list[float],
    values: list[float],
    vref: float | None,
    final: float | None,
    step_time: float | None,
) -> dict[str, Any]:
    """The time at which the response enters the band and stays there.

    The value is the timestamp of the first sample after the **last** exit from
    the band, measured from ``since_time_s``.  Naming the origin matters: a
    settling time is a duration, so a reader must be able to tell which instant
    it was counted from, and ``since`` records whether that was the first
    recorded sample or the last recorded ``input_schedule`` instant.

    "In the band" means ``|vout - reference| <= band * |reference|``, with the
    vref as reference when recorded and the final value otherwise, recorded as
    ``reference_used``.  A trace that is still outside the band at its last
    sample never settled, so it is ``null`` with ``never_settled`` -- never a
    small duration, because that would read as "settled very quickly" and would
    make a ``settling_time_s <= X`` target *prefer* the worst run.  A trace that
    never leaves the band is ``0.0``.

    ``time_in_band_at_end_s`` is the other reading, kept because it is a real
    recorded fact: how long the tail of the trace has been continuously in
    band.  It is not a settling time and must not be used where one is meant.
    """

    if vref is not None:
        reference, reference_used = vref, "vref"
    elif final is not None:
        reference, reference_used = final, "final"
    else:
        reference, reference_used = None, None
    entry: dict[str, Any] = {
        "value": None,
        "unit": METRIC_UNIT_OF["settling_time_s"],
        "reason": None,
        "band": DEFAULT_SETTLING_BAND,
        "reference_used": reference_used,
        "since": None,
        "since_time_s": None,
        "time_in_band_at_end_s": None,
    }
    if reference is None or not times:
        entry["reason"] = NOT_RECORDED
        return entry

    tolerance = abs(DEFAULT_SETTLING_BAND * reference)
    last_outside: int | None = None
    for index, value in enumerate(values):
        if abs(value - reference) > tolerance:
            last_outside = index

    # The tail duration is recorded first: it is true whether or not the
    # response ever settled.
    entry["time_in_band_at_end_s"] = (
        0.0 if last_outside is None else times[-1] - times[last_outside]
    )

    if last_outside is None:
        # In band at every sample: settled from the beginning of the trace.
        settled_at = times[0]
    elif last_outside == len(values) - 1:
        entry["reason"] = NEVER_SETTLED
        return entry
    else:
        settled_at = times[last_outside + 1]

    if step_time is not None and (
        step_time <= settled_at
        or math.isclose(step_time, settled_at, rel_tol=_INSTANT_TOLERANCE, abs_tol=0.0)
    ):
        # ``min`` because the same instant can be recorded one ULP apart; the
        # origin must never be later than the sample it is subtracted from.
        origin, since = min(step_time, settled_at), SETTLED_SINCE_SCHEDULE_STEP
    else:
        origin, since = times[0], SETTLED_SINCE_TRACE_START
    entry["value"] = settled_at - origin
    entry["since"] = since
    entry["since_time_s"] = origin
    return entry


def _steady_state_error(vref: float | None, final: float | None) -> dict[str, Any]:
    """``vout_final - vref``; the sign is preserved, and no vref is ``null``."""

    entry: dict[str, Any] = {
        "value": None,
        "unit": METRIC_UNIT_OF["steady_state_error_v"],
        "reason": None,
    }
    if vref is None:
        entry["reason"] = REFERENCE_NOT_RECORDED
    elif final is None:
        entry["reason"] = NOT_RECORDED
    else:
        entry["value"] = final - vref
    return entry


def _steady_state_window(manifest: Mapping[str, Any]) -> tuple[int, int] | None:
    """Return the recorded ``(start_index, end_index)`` of the steady-state rule.

    The only source is ``manifest.qualification.checks.findings`` and only the
    ``qualification.steady_state`` finding carries it (``docs/72`` section 3).
    A finding without a usable window is skipped, not invented around.
    """

    qualification = manifest.get("qualification")
    if not isinstance(qualification, Mapping):
        return None
    checks = qualification.get("checks")
    findings = checks.get("findings") if isinstance(checks, Mapping) else None
    if not isinstance(findings, list):
        return None
    for finding in findings:
        if not isinstance(finding, Mapping):
            continue
        if finding.get("rule_id") != _STEADY_STATE_RULE:
            continue
        evidence = finding.get("evidence")
        window = evidence.get("window") if isinstance(evidence, Mapping) else None
        if not isinstance(window, Mapping):
            continue
        start = _index(window.get("start_index"))
        end = _index(window.get("end_index"))
        if start is None or end is None or end < start:
            continue
        return start, end
    return None


def _ripple_pp(
    rows: list[Mapping[str, Any]],
    sampling: Mapping[str, Any],
    manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """``max - min`` **only** on the recorded steady-state window.

    The sampling verdict is judged first.  When the trace has at most two
    samples per switching period, a peak-to-peak is an alias of the switching
    waveform, so it is ``null`` with ``sampled_below_nyquist``.  When the
    switching frequency was never recorded the adequacy is *unknown*, and an
    unverified peak-to-peak is reported as ``sampling_adequacy_unknown`` rather
    than as a ripple: the arithmetic would be right and the meaning would be
    wrong.  Only then is the window looked up; without one there is no
    authoritative interval to measure over.
    """

    entry: dict[str, Any] = {
        "value": None,
        "unit": METRIC_UNIT_OF["ripple_pp_v"],
        "reason": None,
        "window": None,
    }
    samples_per_switching = sampling.get("samples_per_switching_period")
    if samples_per_switching is None:
        entry["reason"] = SAMPLING_ADEQUACY_UNKNOWN
        return entry
    # One source of truth: reuse the sampling verdict instead of re-deriving a
    # threshold, so the metric and the sampling section can never disagree
    # about the same trace.
    verdict = sampling.get("nyquist_verdict")
    if verdict == "fail":
        entry["reason"] = sampling.get("nyquist_reason") or SAMPLED_BELOW_NYQUIST
        return entry
    if verdict != "pass":
        entry["reason"] = SAMPLING_ADEQUACY_UNKNOWN
        return entry

    window = _steady_state_window(manifest)
    if window is None:
        entry["reason"] = STEADY_STATE_WINDOW_NOT_RECORDED
        return entry
    start, end = window
    if end >= len(rows):
        # A recorded window that does not exist in this package's trace is not
        # a window; the index pair belongs to a different sample array.
        entry["reason"] = STEADY_STATE_WINDOW_NOT_RECORDED
        return entry

    values = [
        value
        for value in (_finite(row.get("vout")) for row in rows[start : end + 1])
        if value is not None
    ]
    if len(values) < 2:
        entry["reason"] = NOT_RECORDED
        return entry

    entry["value"] = max(values) - min(values)
    entry["window"] = {
        "start_s": _finite(rows[start].get("time_s")),
        "end_s": _finite(rows[end].get("time_s")),
        "sample_count": end - start + 1,
    }
    return entry


# ---------------------------------------------------------------------------
# The envelope
# ---------------------------------------------------------------------------


def _trace(rows: list[Mapping[str, Any]]) -> tuple[list[float], list[float]]:
    """Return the ``(time_s, vout)`` pairs that are finite in both columns.

    A row missing either reading cannot enter any statistic; skipping it beats
    coercing it, and the reported ``window`` then names exactly what was used.
    """

    times: list[float] = []
    values: list[float] = []
    for row in rows:
        time_s = _finite(row.get("time_s"))
        value = _finite(row.get("vout"))
        if time_s is None or value is None:
            continue
        times.append(time_s)
        values.append(value)
    return times, values


def build_summary_metrics(run_dir: str | Path) -> dict[str, Any]:
    """Read one run package and return ``pe-sim.summary-metrics.v1``.

    A directory that is not a run package raises the inspection's own
    :class:`~pe_sim.inspection.RunInspectionError`; the CLI turns that into the
    existing ``RUN_INSPECTION_REJECTED`` envelope.  Nothing is written, and two
    calls on the same package are byte-identical.
    """

    inspection = inspect_run(run_dir)
    directory = Path(inspection.run_dir)

    manifest, _problem = read_json_object(directory / _MANIFEST)
    manifest = manifest if manifest is not None else {}
    config, _problem = read_json_object(directory / _CONFIG_SNAPSHOT)
    config = config if config is not None else {}
    rows_document, _problem = read_json_array(directory / _SAMPLES_JSON)
    rows = (
        [row for row in rows_document if isinstance(row, Mapping)]
        if rows_document is not None
        else []
    )

    sampling = assess_sampling(directory)
    reference = _reference(config)
    vref = reference["vref_v"]

    times, values = _trace(rows)
    final = values[-1] if values else None
    window = {
        "start_s": times[0] if times else None,
        "end_s": times[-1] if times else None,
        "sample_count": len(times),
    }

    metrics = {
        "overshoot_pct": _overshoot(values, vref, final),
        "settling_time_s": _settling_time(
            times, values, vref, final, _last_step_time(config, times)
        ),
        "steady_state_error_v": _steady_state_error(vref, final),
        "ripple_pp_v": _ripple_pp(rows, sampling, manifest),
    }

    return {
        "schema": SUMMARY_METRICS_SCHEMA,
        "schema_version": SUMMARY_METRICS_SCHEMA_VERSION,
        "is_evidence": False,
        "evidence_gate": EVIDENCE_GATE,
        "run_id": _text(manifest.get("run_id")),
        "experiment_id": _text(manifest.get("experiment_id")),
        "reference": reference,
        "window": window,
        "metrics": metrics,
        "sampling": sampling,
    }


# ---------------------------------------------------------------------------
# Human-readable rendering
# ---------------------------------------------------------------------------


def render_summary_metrics(document: Mapping[str, Any]) -> str:
    """Render the envelope as one header line plus one line per metric.

    ``null`` always shows its reason, because "unknown" without a reason is
    indistinguishable from a bug.
    """

    run_id = _text(document.get("run_id")) or "<unrecorded>"
    lines = [f"{run_id} | evidence_gate={EVIDENCE_GATE}"]
    metrics = document.get("metrics")
    metrics = metrics if isinstance(metrics, Mapping) else {}
    for key in METRIC_KEYS:
        entry = metrics.get(key)
        entry = entry if isinstance(entry, Mapping) else {}
        unit = entry.get("unit") or METRIC_UNIT_OF[key]
        value = entry.get("value")
        details = [
            f"{name}={entry[name]}"
            for name in ("basis", "band", "reference_used", "since", "since_time_s")
            if name in entry
        ]
        window = entry.get("window")
        if isinstance(window, Mapping):
            details.append(
                "window={0}..{1}s".format(
                    _text_of(window.get("start_s")),
                    _text_of(window.get("end_s")),
                )
            )
        suffix = f" ({', '.join(details)})" if details else ""
        if value is None:
            reason = entry.get("reason") or "no reason recorded"
            lines.append(f"{key}: null {unit} ({reason}){suffix}")
        else:
            lines.append(f"{key}: {value} {unit}{suffix}")
    return "\n".join(lines)


def _text_of(value: Any) -> str:
    """Render one recorded scalar for a human line; ``null`` stays visible."""

    return "null" if value is None else str(value)


__all__ = [
    "DEFAULT_SETTLING_BAND",
    "EVIDENCE_GATE",
    "METRIC_KEYS",
    "METRIC_UNIT_OF",
    "SETTLED_SINCE_SCHEDULE_STEP",
    "SETTLED_SINCE_TRACE_START",
    "SUMMARY_METRICS_SCHEMA",
    "SUMMARY_METRICS_SCHEMA_VERSION",
    "build_summary_metrics",
    "render_summary_metrics",
]
