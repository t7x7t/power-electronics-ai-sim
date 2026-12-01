"""Check one published run package against a declared acceptance target.

An ``ExperimentSpec`` records what to simulate, never what would count as a
good result, and ``schemas/experiment.schema.json`` is
``additionalProperties: false``.  An acceptance target is therefore a
separate, read-only document (``pe-sim.acceptance-spec.v1``) that lives
**outside** the run package.  Writing it into the package would change
``package_sha256`` and invalidate the record it describes.

This module answers one question: given a spec and a package, is the result
``pass``, ``fail``, or ``unknown``?  Three rules govern every verdict:

- ``fail`` beats ``unknown`` beats ``pass``.  A single failing target fails the
  whole check even when other targets are unmeasurable;
- ``unknown`` is never silently upgraded to ``pass``.  A missing observation, a
  non-finite number, a unit that does not match the declared one, a metric with
  no provider, or a misspelled metric id all produce ``unknown`` with a
  specific reason.  ``0`` and ``false`` are never substituted for "unknown";
- the package must belong to the spec's experiment.  When
  ``spec.experiment_id`` does not match the package, every row is ``unknown``
  and no row may say ``pass``, because a target written for another experiment
  says nothing about this one.

Two read-side sections sit next to the rows and never replace them:

- ``sampling`` (:func:`assess_sampling`) reports the measured sample interval,
  the recorded switching frequency and the resulting samples per switching
  period.  Its Nyquist verdict judges **aliasing only** and never upgrades an
  engineering recommendation into a failure;
- ``analysis_match`` (:func:`assess_analysis_match`) says whether this package
  can answer the declared analysis kind (``docs/60`` section 2C).  When it
  cannot, an otherwise clean numeric pass is capped to ``unknown`` with
  ``analysis_type_not_answerable`` - a run package that never recorded an AC
  sweep cannot prove an AC target by passing a time-domain one.  A failing
  target still wins.

Providers are a registry (``{metric_id: provider}``) whose entries must
declare the unit they produce.  Only metrics backed by authoritative data are
implemented now; the remaining vocabulary words are registered so a misspelling
is visible as ``unknown_metric`` rather than as a silently absent provider.
Adding a provider later must not change the decision logic.

The four result metrics - overshoot, settling time, steady-state error and
ripple peak-to-peak - are **delegated** to :mod:`pe_sim.summary_metrics`, the
single source of their formulas (``docs/72`` section 3, ``docs/73`` section
11).  This module adapts that envelope's readings; it never recomputes them.
`assess_sampling` also lives in :mod:`pe_sim.sampling` and is re-exported here
for existing readers.

This check writes nothing.  ``is_evidence`` is always ``false``: the acceptance
verdict is a reading of the package, not a new piece of evidence and not a
claim conclusion.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from typing import Any, Callable, Mapping

from .checks import CHECK_LEVELS, normalize_check_level
from .claim import CLAIM_CONCLUSIONS
from .inspection import RunInspectionError, inspect_run
from .jsonutil import stable_sha256
from .sampling import assess_sampling, read_json_object
from .summary_metrics import build_summary_metrics
from .time_model import RUNTIME_EVIDENCE_LEVELS


#: Schema tag of the acceptance document a user authors.
ACCEPTANCE_SPEC_SCHEMA = "pe-sim.acceptance-spec.v1"

#: Schema tag of the check result this module produces.
ACCEPTANCE_CHECK_SCHEMA = "pe-sim.acceptance-check.v1"

#: Version shared by both envelopes.  Only a change in the *meaning* of a key
#: bumps it; adding a key does not, because clients must tolerate unknown keys.
ACCEPTANCE_SCHEMA_VERSION = 1

#: Analysis kinds from ``docs/60`` section 2C.  There is no module-level
#: constant elsewhere, so the vocabulary is generated here and documented in
#: ``docs/73``; ``C4`` deliberately covers both small-signal and loop gain.
ANALYSIS_KINDS: tuple[str, ...] = tuple(f"C{index}" for index in range(1, 11))

#: The closed comparator vocabulary.
COMPARATORS: tuple[str, ...] = ("<=", "<", ">=", ">", "within")

#: Requirement keys, in fixed order, and the ladder each value must come from.
REQUIREMENT_LADDERS: Mapping[str, tuple[str, ...]] = {
    "evidence_level": RUNTIME_EVIDENCE_LEVELS,
    "qualification_level": CHECK_LEVELS,
    "claim_conclusion": CLAIM_CONCLUSIONS,
}

#: Every metric the vocabulary knows, with the unit a provider of it must
#: declare.  A metric that is *not* listed here is a misspelling and is
#: reported as ``unknown_metric``.
METRIC_UNITS: Mapping[str, str] = {
    "sample_count": "1",
    "duration_s": "s",
    "overshoot_pct": "%",
    "settling_time_s": "s",
    "steady_state_error_v": "V",
    # ``ripple_pp`` is the vocabulary name; the peak-to-peak value is produced
    # by ``summary_metrics`` as ``ripple_pp_v`` and is a voltage in both.
    "ripple_pp": "V",
    "efficiency": "1",
    "duty_observed": "1",
    "phase_margin_deg": "deg",
    "gain_margin_db": "dB",
}

#: The closed metric vocabulary, in declaration order.
KNOWN_METRICS: tuple[str, ...] = tuple(METRIC_UNITS)

_TARGET_KEYS = frozenset({"id", "metric", "comparator", "value", "unit", "tolerance"})
_TOP_LEVEL_KEYS = frozenset(
    {"schema", "schema_version", "experiment_id", "analysis", "requirements", "targets"}
)
_ANALYSIS_KEYS = frozenset({"kind"})
_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")

# Rank maps.  The evidence and claim ladders are ordered weakest to strongest.
# ``CHECK_LEVELS`` is ordered *strongest* to weakest (``assessed`` first), so
# its rank is inverted: a higher rank always means "at least as good".
_RANKS: Mapping[str, Mapping[str, int]] = {
    "evidence_level": {
        level: rank for rank, level in enumerate(RUNTIME_EVIDENCE_LEVELS)
    },
    "qualification_level": {
        level: len(CHECK_LEVELS) - 1 - rank
        for rank, level in enumerate(CHECK_LEVELS)
    },
    "claim_conclusion": {
        conclusion: rank for rank, conclusion in enumerate(CLAIM_CONCLUSIONS)
    },
}

_METRICS_JSON = "metrics.json"
_CONFIG_SNAPSHOT = "config.snapshot.json"
_MANIFEST = "manifest.json"


class AcceptanceSpecError(ValueError):
    """Raised when an acceptance document cannot be read or does not validate.

    ``reason`` is a stable token a client may branch on; the message is prose
    for a person.  A refusal here is an input error (CLI exit code 2), not a
    verdict about the run.
    """

    def __init__(self, reason: str, message: str) -> None:
        self.reason = reason
        super().__init__(message)


# ---------------------------------------------------------------------------
# The parsed spec
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RequirementSpec:
    """One ``requirements`` entry: the minimum level the run must reach."""

    key: str
    required: str


@dataclass(frozen=True)
class TargetSpec:
    """One ``targets`` entry: a numeric comparison against one metric."""

    id: str
    metric: str
    comparator: str
    value: int | float
    unit: str
    tolerance: float | None


@dataclass(frozen=True)
class AcceptanceSpec:
    """A validated acceptance document plus where it came from."""

    path: str
    digest: str
    document: Mapping[str, Any]
    experiment_id: str
    analysis_kind: str | None
    requirements: tuple[RequirementSpec, ...]
    targets: tuple[TargetSpec, ...]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _reject(reason: str, message: str) -> None:
    raise AcceptanceSpecError(reason, message)


def _closed_keys(value: Mapping[str, Any], allowed: frozenset[str], where: str) -> None:
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        _reject(
            "schema_violation",
            f"{where} contains unknown key(s) {unknown}; "
            "the key set is closed and an unknown key is not ignored",
        )


def _require_text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        _reject("schema_violation", f"{where} must be a non-empty string")
    return value


def _require_finite_number(value: Any, where: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _reject("schema_violation", f"{where} must be a finite number")
    if not math.isfinite(float(value)):
        _reject("schema_violation", f"{where} must be a finite number")
    return value


def _parse_analysis(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        _reject("schema_violation", "analysis must be an object when present")
    _closed_keys(value, _ANALYSIS_KEYS, "analysis")
    kind = _require_text(value.get("kind"), "analysis.kind")
    if kind not in ANALYSIS_KINDS:
        _reject(
            "schema_violation",
            f"analysis.kind {kind!r} is not one of {list(ANALYSIS_KINDS)}",
        )
    return kind


def _parse_requirements(value: Any) -> tuple[RequirementSpec, ...]:
    if value is None:
        return ()
    if not isinstance(value, Mapping):
        _reject("schema_violation", "requirements must be an object when present")
    _closed_keys(value, frozenset(REQUIREMENT_LADDERS), "requirements")
    requirements: list[RequirementSpec] = []
    for key, ladder in REQUIREMENT_LADDERS.items():
        if key not in value:
            continue
        required = _require_text(value.get(key), f"requirements.{key}")
        if required not in ladder:
            _reject(
                "schema_violation",
                f"requirements.{key} {required!r} is not one of {list(ladder)}",
            )
        requirements.append(RequirementSpec(key=key, required=required))
    return tuple(requirements)


def _parse_targets(value: Any) -> tuple[TargetSpec, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        _reject("schema_violation", "targets must be an array when present")
    targets: list[TargetSpec] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        where = f"targets[{index}]"
        if not isinstance(item, Mapping):
            _reject("schema_violation", f"{where} must be an object")
        _closed_keys(item, _TARGET_KEYS, where)
        target_id = _require_text(item.get("id"), f"{where}.id")
        if not _ID_RE.fullmatch(target_id):
            _reject(
                "schema_violation",
                f"{where}.id {target_id!r} must match [a-z][a-z0-9_]*",
            )
        if target_id in seen:
            _reject("schema_violation", f"{where}.id {target_id!r} is not unique")
        seen.add(target_id)
        metric = _require_text(item.get("metric"), f"{where}.metric")
        if not _ID_RE.fullmatch(metric):
            _reject(
                "schema_violation",
                f"{where}.metric {metric!r} must match [a-z][a-z0-9_]*",
            )
        comparator = _require_text(item.get("comparator"), f"{where}.comparator")
        if comparator not in COMPARATORS:
            _reject(
                "schema_violation",
                f"{where}.comparator {comparator!r} is not one of {list(COMPARATORS)}",
            )
        value = _require_finite_number(item.get("value"), f"{where}.value")
        unit = item.get("unit")
        if not isinstance(unit, str) or not unit.strip():
            _reject("schema_violation", f"{where}.unit must be a non-empty string")
        tolerance: float | None = None
        if "tolerance" in item:
            if comparator != "within":
                _reject(
                    "schema_violation",
                    f"{where}.tolerance is only meaningful for comparator 'within'",
                )
            tolerance = float(_require_finite_number(item["tolerance"], f"{where}.tolerance"))
            if tolerance < 0:
                _reject("schema_violation", f"{where}.tolerance must be >= 0")
        elif comparator == "within":
            _reject(
                "schema_violation",
                f"{where} uses comparator 'within' but declares no tolerance",
            )
        targets.append(
            TargetSpec(
                id=target_id,
                metric=metric,
                comparator=comparator,
                value=value,
                unit=unit,
                tolerance=tolerance,
            )
        )
    return tuple(targets)


def parse_acceptance_document(
    document: Any, *, path: str = "<memory>"
) -> AcceptanceSpec:
    """Validate one already-parsed acceptance document.

    Every object in the document has a closed key set: a key this reader does
    not know is an error, not something to ignore.
    """

    if not isinstance(document, Mapping):
        _reject("invalid_document", "an acceptance spec must be a JSON object")
    _closed_keys(document, _TOP_LEVEL_KEYS, "the acceptance spec")
    schema = document.get("schema")
    if schema != ACCEPTANCE_SPEC_SCHEMA:
        _reject(
            "invalid_document",
            f"schema must be {ACCEPTANCE_SPEC_SCHEMA!r}, got {schema!r}",
        )
    version = document.get("schema_version")
    if isinstance(version, bool) or version != ACCEPTANCE_SCHEMA_VERSION:
        _reject(
            "invalid_document",
            f"schema_version must be {ACCEPTANCE_SCHEMA_VERSION}, got {version!r}",
        )
    experiment_id = _require_text(document.get("experiment_id"), "experiment_id")
    analysis_kind = _parse_analysis(document.get("analysis"))
    requirements = _parse_requirements(document.get("requirements"))
    targets = _parse_targets(document.get("targets"))
    if not requirements and not targets:
        _reject(
            "empty_acceptance",
            "requirements and targets are both empty; an acceptance target "
            "that asserts nothing cannot be checked",
        )
    return AcceptanceSpec(
        path=path,
        digest=stable_sha256(document),
        document=document,
        experiment_id=experiment_id,
        analysis_kind=analysis_kind,
        requirements=requirements,
        targets=targets,
    )


def load_acceptance_spec(path: str | Path) -> AcceptanceSpec:
    """Read and validate one acceptance document.

    ``utf-8-sig`` is deliberate: PowerShell 5.1 writes JSON with a BOM, and a
    BOM-prefixed document is valid input, not a corrupt file.
    """

    candidate = Path(path).expanduser()
    try:
        text = candidate.read_text(encoding="utf-8-sig")
    except OSError as exc:
        _reject("invalid_document", f"cannot read acceptance spec {candidate}: {exc}")
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        _reject(
            "invalid_document",
            f"acceptance spec {candidate} is not valid JSON: {exc}",
        )
    try:
        display = str(candidate.resolve())
    except OSError:  # pragma: no cover - defensive
        display = str(candidate)
    return parse_acceptance_document(document, path=display)


# ---------------------------------------------------------------------------
# Metric providers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Observation:
    """One provider reading.  ``unit`` is declared even when the value is not."""

    value: int | float | None
    unit: str
    reason: str | None = None


# The two readers that used to be defined here now live in
# ``pe_sim.sampling`` together with ``assess_sampling``, so this module can
# import that module and ``summary_metrics`` without closing a cycle.
# ``read_json_object`` is imported at the top and used by the providers and by
# ``_read_manifest``.


def _recorded_number(value: Any) -> tuple[int | float | None, str | None]:
    """Return ``(number, None)`` or ``(None, reason)`` for one recorded value."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "not_recorded"
    if not math.isfinite(float(value)):
        return None, "non_finite_observation"
    return value, None


def _sample_count_provider(run_dir: Path) -> Observation:
    """``sample_count`` from the package's own ``metrics.json``, unit ``1``."""

    unit = METRIC_UNITS["sample_count"]
    document, _problem = read_json_object(run_dir / _METRICS_JSON)
    if document is None:
        return Observation(None, unit, "not_recorded")
    value, reason = _recorded_number(document.get("sample_count"))
    return Observation(value, unit, reason)


def _duration_provider(run_dir: Path) -> Observation:
    """``duration_s`` from ``config.snapshot.json``'s ``timebase.duration_s``."""

    unit = METRIC_UNITS["duration_s"]
    document, _problem = read_json_object(run_dir / _CONFIG_SNAPSHOT)
    if document is None:
        return Observation(None, unit, "not_recorded")
    timebase = document.get("timebase")
    if not isinstance(timebase, Mapping):
        return Observation(None, unit, "not_recorded")
    value, reason = _recorded_number(timebase.get("duration_s"))
    return Observation(value, unit, reason)


def _summary_observation(
    run_dir: Path, metric_id: str, summary_key: str
) -> Observation:
    """Read one metric from :mod:`pe_sim.summary_metrics`, never recompute it.

    The formula lives there and only there; this adapter only maps its
    ``{value, unit, reason}`` entry onto an :class:`Observation`.  The reason
    is passed through unchanged so a target row shows ``never_settled`` or
    ``sampled_below_nyquist`` instead of a generic ``not_recorded``.
    """

    summary = build_summary_metrics(run_dir)
    entry = summary["metrics"][summary_key]
    return Observation(entry["value"], METRIC_UNITS[metric_id], entry["reason"])


def _overshoot_provider(run_dir: Path) -> Observation:
    return _summary_observation(run_dir, "overshoot_pct", "overshoot_pct")


def _settling_time_provider(run_dir: Path) -> Observation:
    return _summary_observation(run_dir, "settling_time_s", "settling_time_s")


def _steady_state_error_provider(run_dir: Path) -> Observation:
    return _summary_observation(
        run_dir, "steady_state_error_v", "steady_state_error_v"
    )


def _ripple_provider(run_dir: Path) -> Observation:
    # The acceptance vocabulary calls the metric ``ripple_pp`` while the
    # summary envelope calls the peak-to-peak value ``ripple_pp_v``; the unit
    # is ``V`` in both, and the definition exists only in ``summary_metrics``.
    return _summary_observation(run_dir, "ripple_pp", "ripple_pp_v")


#: The provider registry.  A later stage adds entries here and nothing else.
METRIC_PROVIDERS: Mapping[str, Callable[[Path], Observation]] = {
    "sample_count": _sample_count_provider,
    "duration_s": _duration_provider,
    "overshoot_pct": _overshoot_provider,
    "settling_time_s": _settling_time_provider,
    "steady_state_error_v": _steady_state_error_provider,
    "ripple_pp": _ripple_provider,
}


#: Analysis kinds this package cannot answer, with the stable reason token and
#: a one-sentence note naming what *would* answer them.  A note is guidance
#: only and never participates in the verdict.
_UNANSWERABLE_KINDS: Mapping[str, tuple[str, str]] = {
    "C3": (
        "requires_study:pss_convergence",
        "produce a periodic steady-state answer with `pe-sim study` "
        "(durations extended until convergence); one time-domain run does not "
        "demonstrate PSS convergence",
    ),
    "C4": (
        "requires_capability_analysis:ac",
        "produce AC small-signal loop-gain readings with `pe-sim capability` "
        "(kind `ac`); a time-domain package records no phase or gain margin",
    ),
    "C5": (
        "requires_capability_analysis:impedance",
        "produce input/output impedance readings with `pe-sim capability` "
        "(kind `impedance`); a time-domain package records no impedance sweep",
    ),
    "C6": (
        "requires_capability_analysis:loss",
        "produce a loss breakdown with `pe-sim capability` (kind `loss`); this "
        "package records no per-device loss accounting",
    ),
    "C8": (
        "out_of_scope:thermal_state_not_modelled",
        "thermal state is not modelled by this kernel (docs/43); a C8 answer "
        "needs a plant that records a thermal network, which this package "
        "does not have",
    ),
    "C9": (
        "requires_study:monte_carlo",
        "produce a tolerance/Monte Carlo answer with `pe-sim study` (seeded "
        "draws per point); a single run is one sample, not a distribution",
    ),
}

#: The row identifier of the qualification rule a C2 answer must be built on.
_STEADY_STATE_RULE = "qualification.steady_state"

_ANALYSIS_MATCH_NOT_DECLARED: Mapping[str, Any] = {
    "declared": False,
    "kind": None,
    "verdict": None,
    "reason": "no_analysis_declared",
    "notes": [],
}


# ---------------------------------------------------------------------------
# Analysis-type matching
# ---------------------------------------------------------------------------


def _qualification_findings(inspection: Any) -> list[Mapping[str, Any]]:
    """Return the recorded qualification findings from their single source.

    The findings are read from ``inspection.summary["qualification"]`` only:
    the inspection copies the manifest's ``qualification`` section verbatim,
    so both routes name the same document, and reading one route keeps C2
    deterministic even if the two ever disagree.  ``checks.findings`` wins
    over a bare ``findings`` key, mirroring how ``run-summary`` reads them.
    """

    qualification = inspection.summary.get("qualification")
    if not isinstance(qualification, Mapping):
        return []
    checks = qualification.get("checks")
    recorded = checks.get("findings") if isinstance(checks, Mapping) else None
    if recorded is None:
        recorded = qualification.get("findings")
    if not isinstance(recorded, list):
        return []
    return [item for item in recorded if isinstance(item, Mapping)]


def assess_analysis_match(
    kind: str | None,
    *,
    sampling: Mapping[str, Any],
    inspection: Any,
) -> dict[str, Any]:
    """Answer "can this package answer the declared analysis kind?".

    The matrix follows ``docs/60`` section 2C and ``docs/73`` section 9.  Its
    discipline is the same as the rest of this module: ``fail`` is reserved
    for a genuine miss (C7 inheriting ``below_nyquist``); "this package cannot
    answer that kind" is always ``unknown`` with a reason, never ``pass`` and
    never a numeric comparison against an unrelated reading.

    C2 is decided from the recorded ``qualification.steady_state`` finding
    only, read from ``inspection.summary["qualification"]`` (see
    :func:`_qualification_findings`).  A warning means the steady state was
    not reached, so the answer stays ``unknown``; no finding at all means the
    rule never ran, which is also ``unknown``.  ``notes`` carry one
    actionable sentence for kinds this package cannot answer; they are
    guidance and never change ``verdict``.
    """

    if kind is None:
        return {**_ANALYSIS_MATCH_NOT_DECLARED, "notes": []}
    if kind not in ANALYSIS_KINDS:
        raise ValueError(
            f"analysis kind {kind!r} is not one of {list(ANALYSIS_KINDS)}"
        )

    sample_count = sampling.get("sample_count")
    enough_samples = (
        isinstance(sample_count, int)
        and not isinstance(sample_count, bool)
        and sample_count >= 2
    )

    verdict: str
    reason: str | None
    notes: list[str] = []

    if kind in {"C1", "C10"}:
        if enough_samples:
            verdict, reason = "pass", None
        else:
            verdict, reason = "unknown", "fewer_than_two_samples"
    elif kind == "C2":
        steady = [
            finding
            for finding in _qualification_findings(inspection)
            if finding.get("rule_id") == _STEADY_STATE_RULE
        ]
        if not steady:
            verdict, reason = "unknown", "steady_state_rule_not_evaluated"
        elif any(finding.get("severity") == "warning" for finding in steady):
            verdict, reason = "unknown", "steady_state_not_reached"
        else:
            verdict, reason = "pass", None
    elif kind == "C7":
        inherited = sampling.get("nyquist_verdict")
        verdict = inherited if inherited in {"pass", "fail", "unknown"} else "unknown"
        nyquist_reason = sampling.get("nyquist_reason")
        reason = f"sampling:{nyquist_reason}" if nyquist_reason else None
    else:
        token, note = _UNANSWERABLE_KINDS[kind]
        verdict, reason = "unknown", token
        notes.append(note)

    return {
        "declared": True,
        "kind": kind,
        "verdict": verdict,
        "reason": reason,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# Checking
# ---------------------------------------------------------------------------


def _coerce_spec(spec: AcceptanceSpec | Mapping[str, Any] | str | Path) -> AcceptanceSpec:
    if isinstance(spec, AcceptanceSpec):
        return spec
    if isinstance(spec, (str, Path)):
        return load_acceptance_spec(spec)
    if isinstance(spec, Mapping):
        return parse_acceptance_document(spec)
    _reject("invalid_document", f"cannot read {type(spec).__name__} as an acceptance spec")


def _read_manifest(run_dir: Path) -> Mapping[str, Any]:
    document, problem = read_json_object(run_dir / _MANIFEST)
    if document is None:
        raise RunInspectionError(f"manifest.json is {problem}")
    return document


def _observed_requirement(
    key: str, inspection: Any, manifest: Mapping[str, Any]
) -> str | None:
    """Copy the recorded level for one requirement; never re-derive it."""

    if key == "evidence_level":
        value = manifest.get("evidence_level")
        return value if isinstance(value, str) and value else None
    if key == "qualification_level":
        recorded = manifest.get("qualification")
        raw = recorded.get("level") if isinstance(recorded, Mapping) else None
        if not isinstance(raw, str) or not raw:
            return None
        try:
            return normalize_check_level(raw)
        except ValueError:
            return raw
    if key == "claim_conclusion":
        claim = inspection.summary.get("claim")
        value = claim.get("conclusion") if isinstance(claim, Mapping) else None
        return value if isinstance(value, str) and value else None
    raise KeyError(key)  # pragma: no cover - the caller iterates the closed map


def _requirement_row(
    requirement: RequirementSpec,
    inspection: Any,
    manifest: Mapping[str, Any],
    *,
    mismatch: bool,
) -> dict[str, Any]:
    observed = _observed_requirement(requirement.key, inspection, manifest)
    if mismatch:
        verdict, reason = "unknown", "spec_experiment_id_mismatch"
    elif observed is None:
        verdict, reason = "unknown", "not_recorded"
    elif observed not in _RANKS[requirement.key]:
        verdict, reason = "unknown", "unrecognized_level"
    elif _RANKS[requirement.key][observed] >= _RANKS[requirement.key][requirement.required]:
        verdict, reason = "pass", None
    else:
        verdict, reason = "fail", "below_required"
    return {
        "key": requirement.key,
        "required": requirement.required,
        "observed": observed,
        "verdict": verdict,
        "reason": reason,
    }


def _compare(target: TargetSpec, observed: int | float) -> bool:
    left = float(observed)
    right = float(target.value)
    if target.comparator == "<=":
        return left <= right
    if target.comparator == "<":
        return left < right
    if target.comparator == ">=":
        return left >= right
    if target.comparator == ">":
        return left > right
    # ``within`` is the only remaining validated comparator; the parser
    # requires a tolerance for it.
    return abs(left - right) <= float(target.tolerance or 0.0)


def _target_row(run_dir: Path, target: TargetSpec, *, mismatch: bool) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": target.id,
        "metric": target.metric,
        "comparator": target.comparator,
        "value": target.value,
        "unit": target.unit,
        "observed": None,
        "observed_unit": None,
        "verdict": "unknown",
        "reason": None,
    }
    if mismatch:
        # The spec describes another experiment.  Reading the package's
        # metrics would dress a meaningless comparison as a measurement, so
        # every row stays unknown without consulting a provider.
        row["reason"] = "spec_experiment_id_mismatch"
        return row
    provider = METRIC_PROVIDERS.get(target.metric)
    if provider is None:
        row["reason"] = (
            "no_provider" if target.metric in METRIC_UNITS else "unknown_metric"
        )
        return row
    observation = provider(run_dir)
    row["observed"] = observation.value
    row["observed_unit"] = observation.unit
    if observation.reason is not None:
        row["reason"] = observation.reason
        return row
    if observation.unit != target.unit:
        # A declared unit that differs from the produced one is exactly the
        # ``µF`` vs ``mF`` class of mistake; compare nothing.
        row["reason"] = "unit_mismatch"
        return row
    if observation.value is None:
        # A provider that reports no reason but no value is still not a
        # measurement; never compare ``None`` and never substitute zero.
        row["reason"] = "not_recorded"
        return row
    if _compare(target, observation.value):
        row["verdict"] = "pass"
    else:
        row["verdict"] = "fail"
        row["reason"] = "outside_target"
    return row


def _verdict(rows: list[Mapping[str, Any]]) -> str:
    verdicts = [row["verdict"] for row in rows]
    if "fail" in verdicts:
        return "fail"
    if "unknown" in verdicts:
        return "unknown"
    return "pass"


def check_acceptance(
    spec: AcceptanceSpec | Mapping[str, Any] | str | Path,
    run_dir: str | Path,
) -> dict[str, Any]:
    """Check one package against one spec and return ``pe-sim.acceptance-check.v1``.

    ``spec`` may be an already-validated :class:`AcceptanceSpec`, a document
    mapping, or a path.  A path or mapping is validated here; an invalid one
    raises :class:`AcceptanceSpecError`, and a path that is not a run package
    raises :class:`RunInspectionError`.  The package is never written.

    Two read-side sections are always included.  ``sampling`` describes how the
    package was sampled (:func:`assess_sampling`), and ``analysis_match`` says
    whether that package can answer the declared analysis kind
    (:func:`assess_analysis_match`).  The verdict is then capped: when a kind
    is declared and the package cannot answer it, an otherwise clean numeric
    pass is downgraded to ``unknown`` with ``analysis_type_not_answerable``,
    because "every target happened to be satisfied" is not an answer to a
    question this package never recorded.  A failing target still wins: the
    cap never hides a real miss behind ``unknown``.
    """

    parsed = _coerce_spec(spec)
    inspection = inspect_run(run_dir)
    directory = Path(inspection.run_dir)
    manifest = _read_manifest(directory)

    sampling = assess_sampling(directory)
    analysis_match = assess_analysis_match(
        parsed.analysis_kind, sampling=sampling, inspection=inspection
    )

    recorded_experiment = manifest.get("experiment_id")
    experiment_id = (
        recorded_experiment
        if isinstance(recorded_experiment, str) and recorded_experiment
        else None
    )
    # A package that records no experiment_id cannot be confirmed to belong to
    # the spec's experiment, so it is treated as a mismatch rather than a
    # match-by-default.
    mismatch = experiment_id != parsed.experiment_id

    requirements = [
        _requirement_row(requirement, inspection, manifest, mismatch=mismatch)
        for requirement in parsed.requirements
    ]
    targets = [
        _target_row(directory, target, mismatch=mismatch) for target in parsed.targets
    ]
    rows: list[Mapping[str, Any]] = [*requirements, *targets]
    counts = {"pass": 0, "fail": 0, "unknown": 0}
    for row in rows:
        counts[row["verdict"]] += 1

    # An empty row set is the *absence* of a check, never a pass.  Loading a
    # document rejects an empty spec, but an ``AcceptanceSpec`` built in memory
    # can still reach here, and a vacuous pass is the one verdict that would
    # let a missing check read as a green light.
    empty = not rows
    verdict = "unknown" if empty else _verdict(rows)

    reason: str | None = None
    if mismatch:
        reason = "spec_experiment_id_mismatch"
    elif empty:
        reason = "empty_acceptance"
    elif (
        parsed.analysis_kind is not None
        and analysis_match["verdict"] != "pass"
        and verdict == "pass"
    ):
        # Only a *declared* kind can cap the verdict: with no declaration the
        # ``analysis_match`` verdict is ``None``, which must not silently turn
        # a clean pass into an unknown.  A failing target never reaches this
        # branch, which is what keeps ``fail`` dominant.
        verdict = "unknown"
        reason = "analysis_type_not_answerable"

    unknown_metrics = sorted(
        {
            target.metric
            for target in parsed.targets
            if target.metric not in METRIC_PROVIDERS
        }
    )

    run_id = inspection.summary.get("run_id")
    document: dict[str, Any] = {
        "schema": ACCEPTANCE_CHECK_SCHEMA,
        "schema_version": ACCEPTANCE_SCHEMA_VERSION,
        "is_evidence": False,
        "spec": {
            "path": parsed.path,
            "digest": parsed.digest,
            "schema": ACCEPTANCE_SPEC_SCHEMA,
        },
        "run_id": run_id if isinstance(run_id, str) and run_id else None,
        "experiment_id": experiment_id,
        "analysis": {
            "declared": parsed.analysis_kind is not None,
            "kind": parsed.analysis_kind,
        },
        "analysis_match": analysis_match,
        "sampling": sampling,
        "requirements": requirements,
        "targets": targets,
        "verdict": verdict,
        "counts": counts,
        "unknown_metrics": unknown_metrics,
    }
    if reason is not None:
        document["reason"] = reason
    return document


# ---------------------------------------------------------------------------
# Human-readable rendering
# ---------------------------------------------------------------------------


def render_acceptance_check(document: Mapping[str, Any]) -> str:
    """Render one check as a few lines, never as a field dump.

    The first line is ``verdict | pass/fail/unknown counts | run_id``.  After
    it, only the entries that did not pass are listed with their reason, plus
    the metric ids that have no provider.
    """

    counts = document.get("counts") or {}
    run_id = document.get("run_id") or "<unrecorded>"
    counts_text = "pass={0} fail={1} unknown={2}".format(
        counts.get("pass", 0),
        counts.get("fail", 0),
        counts.get("unknown", 0),
    )
    lines = [
        " | ".join(
            (
                str(document.get("verdict") or "<unrecorded>"),
                counts_text,
                str(run_id),
            )
        )
    ]
    reason = document.get("reason")
    if isinstance(reason, str) and reason:
        lines.append(f"reason: {reason}")

    rows: list[tuple[str, Mapping[str, Any]]] = []
    for row in document.get("requirements") or ():
        rows.append(("requirement", row))
    for row in document.get("targets") or ():
        rows.append(("target", row))
    failing = [
        (kind, row)
        for kind, row in rows
        if isinstance(row, Mapping) and row.get("verdict") != "pass"
    ]
    if failing:
        for kind, row in failing:
            label = row.get("id") or row.get("key") or "<unnamed>"
            lines.append(
                f"{kind} {label}: {row.get('verdict')} "
                f"({row.get('reason') or 'no reason recorded'})"
            )
    elif rows:
        verdict = document.get("verdict")
        if verdict == "pass":
            lines.append(f"all {len(rows)} entries pass")
        else:
            # Every row passed but the document is not ``pass``.  The cap in
            # ``docs/73`` section 9 (an analysis type this package cannot
            # answer) is the only way to get here, and "all N entries pass"
            # alone would hide exactly the fact the cap exists to report.
            lines.append(
                f"all {len(rows)} entries pass; the overall verdict is "
                f"{verdict or '<unrecorded>'}, not pass"
            )

    unknown_metrics = document.get("unknown_metrics") or []
    if unknown_metrics:
        lines.append("unknown metrics: " + ", ".join(str(item) for item in unknown_metrics))
    return "\n".join(lines)


__all__ = [
    "ACCEPTANCE_CHECK_SCHEMA",
    "ACCEPTANCE_SCHEMA_VERSION",
    "ACCEPTANCE_SPEC_SCHEMA",
    "ANALYSIS_KINDS",
    "AcceptanceSpec",
    "AcceptanceSpecError",
    "COMPARATORS",
    "KNOWN_METRICS",
    "METRIC_PROVIDERS",
    "METRIC_UNITS",
    "Observation",
    "REQUIREMENT_LADDERS",
    "RequirementSpec",
    "TargetSpec",
    "assess_analysis_match",
    "assess_sampling",
    "check_acceptance",
    "load_acceptance_spec",
    "parse_acceptance_document",
    "render_acceptance_check",
]
