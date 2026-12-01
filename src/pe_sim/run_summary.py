"""Read-only aggregate view of one published run package.

``pe-sim run-summary`` answers the questions a person asks before reading a
package in detail: what ran, is the package intact, what did the recorded
gates and checks say, and what may be claimed.  It is an *aggregation* of
documents that already exist, not a second measurement of them:

- this view is **not evidence** (``is_evidence`` is always ``false``); the
  authoritative record stays the published package plus its manifest;
- it **does not recompute** a level.  The claim conclusion is copied from
  :func:`pe_sim.inspection.inspect_run`, the evidence level from
  ``manifest.evidence_level``, and the qualification level from
  ``manifest.qualification.level``.  Re-deriving any of them here would create
  a second definition of the same word;
- it **does not guess an analysis type**.  The run documents record no
  ``analysis`` key.  A declaration is read only from an acceptance spec
  (``pe-sim.acceptance-spec.v1``) that lives *outside* the package; when no
  spec exists, ``analysis.declared`` stays ``false`` and the reason names the
  exact path that was checked.  Inferring a kind from ``plant_id`` would be a
  guess dressed as a declaration;
- it **does not write**.  No run directory, no cache, no temporary file is
  touched, because any write changes the package's ``package_sha256`` and
  invalidates the very record it is describing.

The optional ``acceptance`` section is the ``pe-sim.acceptance-check.v1``
result of checking this package against that spec.  Like the rest of this
view it is ``is_evidence: false``: a ``pass`` here is a reading, never a new
evidence level, a claim, or a manifest fact.

``sampling`` and ``analysis_match`` are always present and are the same
readings ``check-acceptance`` embeds: the first describes the measured sample
interval and the recorded switching frequency, the second says whether this
package can answer the declared analysis kind at all.  Both are recomputed
from the package with the same functions, so the summary and a direct
``check-acceptance`` agree by construction.  The sampling assessment opens
``samples.json`` and ``config.snapshot.json``; those reads belong to that
reader (which reports every missing input as a reason), not to the ``sources``
list, exactly as ``inspect-run``'s integrity reads are not attributed here.
When no kind is declared, ``analysis_match`` is ``declared: false`` with
``no_analysis_declared`` - a kind is never inferred from ``plant_id``.

Every value this view cannot read is ``null`` accompanied by a ``*_reason``.
``0``, ``false``, ``[]`` and ``""`` are never used to mean "unknown": those
read as "compared and found empty".  The single empty list that is a normal
outcome is ``gates == []``, because a preflight document that records no gates
really did record none.

Two facts are inferred rather than declared, and each says so where it appears:

- ``lineage.previous_by_experiment`` is computed from ``catalog.scan_runs``
  (same ``experiment_id``, older ``created_at``) and ``derived_by`` names the
  rule instead of presenting the result as a recorded parent;
- ``consistency`` compares recorded documents with each other.  Only a
  comparison that actually ran appears in ``checked``; a missing sidecar is
  reported as "not compared", never as "consistent".

``sources`` names the documents *this view* opened itself, sorted.  Integrity
verification reads more files; reporting those here would attribute
``inspect-run``'s reads to this view, so they stay with their own reader.

``metrics`` is the one section this view does not read from a document.  It is
the ``pe-sim.summary-metrics.v1`` envelope of
:func:`pe_sim.summary_metrics.build_summary_metrics`, embedded verbatim - not
trimmed, not reshaped, and never recomputed here, because that module is the
only place the four result formulas are defined.  ``metrics_source`` says so
explicitly: it is a computed reading, not a file inside the package.  A
package that cannot produce the envelope (an incomplete package, an unreadable
document) leaves ``metrics`` null with ``metrics_reason`` naming the failure;
the rest of the summary is still readable, so the command does not fail.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .catalog import CatalogError, scan_runs
from .checks import normalize_check_level
from .identity import CONTROLLER_STATUS_MEANINGS, controller_baseline
from .inspection import RunInspection, RunInspectionError, inspect_run
from .spec_check import (
    AcceptanceSpecError,
    assess_analysis_match,
    assess_sampling,
    check_acceptance,
    load_acceptance_spec,
)
from .summary_metrics import build_summary_metrics


#: Schema tag for the envelope returned by ``pe-sim run-summary``.
RUN_SUMMARY_SCHEMA = "pe-sim.run-summary.v1"

#: Envelope version.  Only a change in the *meaning* of a key bumps it; adding
#: a key does not, because clients must tolerate unknown keys.
RUN_SUMMARY_SCHEMA_VERSION = 1

_MANIFEST = "manifest.json"
_PREFLIGHT = "preflight.json"
_QUALIFICATION = "qualification.json"

_IDENTITY_FIELDS: tuple[str, ...] = (
    "run_id",
    "experiment_id",
    "status",
    "run_mode",
    "created_at",
    "source_commit",
    "working_tree_status",
)
_FINDING_FIELDS: tuple[str, ...] = ("rule_id", "severity", "passed", "category", "message")

#: The acceptance spec is looked up next to the runs root, never inside the
#: package: writing it there would change ``package_sha256``.
_SPECS_DIRECTORY = "specs"

#: Prefix of the analysis reason when no acceptance spec was found.  The rest
#: of the reason is the exact path that was checked, so a typo in the filename
#: is visible instead of looking like "no declaration exists".
_NO_SPEC_REASON = "no_spec_declared"

#: The intent sidecar is not read in this version at all; saying so is more
#: honest than an empty section that looks like a recorded empty intent.
_INTENT_REASON = "no_intent_sidecar"

#: How the ``metrics`` section was produced.  It is not a package file, and
#: ``sources`` lists only documents, so the provenance travels in its own key.
_METRICS_SOURCE = (
    "computed: pe-sim.summary-metrics.v1 from build_summary_metrics "
    "(not a file inside the package)"
)


# ---------------------------------------------------------------------------
# Recorded-value helpers
# ---------------------------------------------------------------------------


def _text(value: Any) -> str | None:
    """Return a recorded non-empty string, never a coerced one."""

    return value if isinstance(value, str) and value else None


def _flag(value: Any) -> bool | None:
    """Return a recorded boolean; anything else is unknown, not ``False``."""

    return value if isinstance(value, bool) else None


def _read_object(path: Path) -> tuple[Mapping[str, Any] | None, str | None]:
    """Read one JSON object, reporting *why* it could not be read."""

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


def _normalized_level(value: Any) -> Any:
    """Map a recorded check level onto the current vocabulary when possible."""

    try:
        return normalize_check_level(value)
    except ValueError:
        return value


# ---------------------------------------------------------------------------
# Sections read from recorded documents
# ---------------------------------------------------------------------------


def _evidence_section(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Copy the recorded evidence level and the recorded limits, if any."""

    level = _text(manifest.get("evidence_level"))
    limits: Any = None
    recorded_limits = False
    for key in ("limits", "limitations"):
        if key in manifest:
            limits = manifest[key]
            recorded_limits = True
            break
    section: dict[str, Any] = {"level": level, "limits": limits}
    if level is None:
        section["level_reason"] = "manifest records no evidence_level"
    if not recorded_limits:
        section["limits_reason"] = "manifest records neither a 'limits' nor a 'limitations' key"
    return section


def _package_section(inspection: RunInspection, manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Describe integrity and the recorded package identity."""

    run_ok = _flag(inspection.summary.get("run_ok"))
    package_sha256 = _text(manifest.get("package_sha256"))
    section: dict[str, Any] = {
        "integrity": inspection.status,
        "run_ok": run_ok,
        "problems": list(inspection.problems),
        "package_sha256": package_sha256,
    }
    if run_ok is None:
        section["run_ok_reason"] = "inspection recorded no run outcome"
    if package_sha256 is None:
        section["package_sha256_reason"] = "manifest records no package_sha256"
    return section


def _gate_rows(
    document: Mapping[str, Any] | None, problem: str | None
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Return the recorded gates in their recorded order, or why there are none.

    ``[]`` is returned only when ``preflight.json`` exists and records an empty
    ``gates`` array: that is a recorded fact, not an invented emptiness.
    """

    if problem == "missing":
        return None, "this package records no preflight.json"
    if problem is not None:
        return None, f"preflight.json is {problem}"
    recorded = document.get("gates") if document is not None else None
    if not isinstance(recorded, list):
        return None, "preflight.json records no gates array"
    rows: list[dict[str, Any]] = []
    for item in recorded:
        if isinstance(item, Mapping):
            rows.append(
                {"gate_id": _text(item.get("gate_id")), "status": _text(item.get("status"))}
            )
        else:
            # A gate this reader cannot read is still a recorded gate; keeping
            # the row with null fields preserves the count instead of dropping it.
            rows.append({"gate_id": None, "status": None})
    return rows, None


def _finding_rows(
    checks: Mapping[str, Any] | None, section: Mapping[str, Any]
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Copy recorded findings from the checks block, or from the section itself."""

    recorded = None
    if checks is not None:
        recorded = checks.get("findings")
    if recorded is None:
        recorded = section.get("findings")
    if not isinstance(recorded, list):
        return None, "no findings array is recorded"
    rows: list[dict[str, Any]] = []
    for item in recorded:
        if not isinstance(item, Mapping):
            rows.append({field: None for field in _FINDING_FIELDS})
            continue
        rows.append(
            {
                field: _flag(item.get(field)) if field == "passed" else _text(item.get(field))
                for field in _FINDING_FIELDS
            }
        )
    return rows, None


def _checks_block(recorded: Mapping[str, Any]) -> Mapping[str, Any] | None:
    checks = recorded.get("checks")
    return checks if isinstance(checks, Mapping) else None


def _qualification_section(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Copy the recorded qualification result; never re-derive it."""

    recorded = manifest.get("qualification")
    if not isinstance(recorded, Mapping):
        return {
            "level": None,
            "passed": None,
            "limitations": None,
            "findings": None,
            "reason": "manifest records no qualification section",
        }
    checks = _checks_block(recorded)
    level = _text(recorded.get("level"))
    if level is None and checks is not None:
        level = _text(checks.get("level"))
    passed = _flag(recorded.get("passed"))
    if passed is None and checks is not None:
        passed = _flag(checks.get("passed"))
    limitations: Any = recorded.get("limitations")
    if not isinstance(limitations, list) and checks is not None:
        limitations = checks.get("limitations")
    limitations_value = list(limitations) if isinstance(limitations, list) else None
    findings, findings_problem = _finding_rows(checks, recorded)
    section: dict[str, Any] = {
        "level": level,
        "passed": passed,
        "limitations": limitations_value,
        "findings": findings,
    }
    if level is None:
        section["level_reason"] = "manifest records no qualification level"
    if passed is None:
        section["passed_reason"] = "manifest records no qualification passed flag"
    if limitations_value is None:
        section["limitations_reason"] = "manifest records no qualification limitations list"
    if findings is None:
        section["findings_reason"] = findings_problem
    return section


def _applicability_section(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Copy the recorded applicability result; never re-derive it."""

    recorded = manifest.get("applicability")
    if not isinstance(recorded, Mapping):
        return {
            "level": None,
            "passed": None,
            "blocked": None,
            "findings": None,
            "reason": "manifest records no applicability section",
        }
    checks = _checks_block(recorded)
    level = _text(recorded.get("level"))
    if level is None and checks is not None:
        level = _text(checks.get("level"))
    passed = _flag(recorded.get("passed"))
    if passed is None and checks is not None:
        passed = _flag(checks.get("passed"))
    blocked = _flag(recorded.get("blocked"))
    findings, findings_problem = _finding_rows(checks, recorded)
    section: dict[str, Any] = {
        "level": level,
        "passed": passed,
        "blocked": blocked,
        "findings": findings,
    }
    if level is None:
        section["level_reason"] = "manifest records no applicability level"
    if passed is None:
        section["passed_reason"] = "manifest records no applicability passed flag"
    if blocked is None:
        section["blocked_reason"] = "manifest records no applicability blocked flag"
    if findings is None:
        section["findings_reason"] = findings_problem
    return section


def _safety_section(manifest: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Return the recorded safety flag, or ``None`` with the reason."""

    recorded = manifest.get("safety")
    if not isinstance(recorded, Mapping):
        return None, "manifest records no safety section"
    passed = _flag(recorded.get("passed"))
    section: dict[str, Any] = {"passed": passed}
    if passed is None:
        section["passed_reason"] = "manifest records no safety passed flag"
    return section, None


def _resume_source(manifest: Mapping[str, Any]) -> Any:
    """Return ``manifest.recovery.source`` exactly as recorded, or ``None``."""

    recovery = manifest.get("recovery")
    if not isinstance(recovery, Mapping):
        return None
    source = recovery.get("source")
    if isinstance(source, Mapping):
        return dict(source)
    return source if isinstance(source, str) else None


def _lineage_section(directory: Path, manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Describe the three lineage tiers, labelling the one that is inferred.

    ``parent_run_id`` stays ``null``: nothing in this package declares a parent.
    ``resume_source`` is the recorded recovery source.  ``previous_by_experiment``
    is *derived* from the catalog and only pairs runs of the same
    ``experiment_id``; a missing ``experiment_id`` therefore yields ``null``
    with a reason rather than a cross-experiment guess.
    """

    run_id = _text(manifest.get("run_id"))
    experiment_id = _text(manifest.get("experiment_id"))
    created_at = _text(manifest.get("created_at"))
    section: dict[str, Any] = {
        "parent_run_id": None,
        "resume_source": _resume_source(manifest),
        "previous_by_experiment": None,
        "derived_by": "",
        "reason": None,
    }
    if experiment_id is None:
        section["derived_by"] = "manifest records no experiment_id; no lineage is inferred"
        section["reason"] = "no_experiment_id"
        return section
    if created_at is None:
        section["derived_by"] = "manifest records no created_at; the order of runs is unknown"
        section["reason"] = "no_created_at"
        return section
    try:
        catalog = scan_runs(directory.parent, max_depth=1)
    except CatalogError:
        section["derived_by"] = "the runs root could not be scanned"
        section["reason"] = "catalog_unavailable"
        return section

    root = Path(catalog.root)
    same_experiment = 0
    candidates = []
    for entry in catalog.runs:
        if entry.experiment_id != experiment_id:
            continue
        same_experiment += 1
        # The same run_id under another directory is a copy of this package,
        # and a directory that is this package is this package; neither is a
        # predecessor.
        if entry.run_id == run_id:
            continue
        if (root / entry.path).resolve() == directory:
            continue
        if entry.created_at is None or entry.created_at >= created_at:
            continue
        candidates.append(entry)

    if not candidates:
        section["derived_by"] = (
            "no other run of this experiment under the same root"
            if same_experiment <= 1
            else "no run of this experiment has an older created_at"
        )
        return section
    # Newest older run; ``run_id`` breaks a ``created_at`` tie so the answer is
    # deterministic even when two packages share a timestamp.
    previous = max(candidates, key=lambda entry: (entry.created_at, entry.run_id))
    section["previous_by_experiment"] = previous.run_id
    section["derived_by"] = "same experiment_id, older created_at"
    return section


def _default_spec_path(
    directory: Path, experiment_id: str | None
) -> tuple[Path | None, str | None]:
    """Return ``<run_dir>/../specs/<experiment_id>.json`` or why it cannot exist.

    The package itself is never a candidate: an acceptance spec inside the run
    directory would change the package digest it is meant to describe.

    ``experiment_id`` comes from the package's own manifest, so it is input,
    not a trusted path component.  ``../`` or an absolute drive therefore must
    not escape the ``specs`` directory: a manifest recording
    ``"../../elsewhere/spec"`` would otherwise make the *default* lookup read
    an acceptance spec from outside the runs root.  An explicit ``--spec``
    path is a caller's own choice and stays unrestricted; only the derived
    default is contained.
    """

    if experiment_id is None:
        return None, (
            "manifest records no experiment_id, so "
            "<run_dir>/../specs/<experiment_id>.json cannot be formed"
        )
    specs_root = directory.parent / _SPECS_DIRECTORY
    try:
        resolved_root = specs_root.resolve()
        candidate = (specs_root / f"{experiment_id}.json").resolve()
        candidate.relative_to(resolved_root)
    except (OSError, ValueError):
        return None, (
            f"experiment_id {experiment_id!r} is not a safe path component, so "
            "<run_dir>/../specs/<experiment_id>.json cannot be formed"
        )
    return candidate, None


def _spec_sections(
    directory: Path,
    manifest: Mapping[str, Any],
    spec_path: str | Path | None,
) -> tuple[dict[str, Any], dict[str, Any] | None, str | None]:
    """Return ``(analysis, acceptance, acceptance_reason)``.

    Nothing is guessed.  A missing spec leaves ``analysis.declared`` false and
    names the exact path that was looked for.  A spec that exists but does not
    validate is reported as such; it is not silently ignored, and the summary
    of the package still succeeds.
    """

    experiment_id = _text(manifest.get("experiment_id"))
    if spec_path is not None:
        candidate = Path(spec_path).expanduser()
        try:
            candidate = candidate.resolve()
        except OSError:  # pragma: no cover - defensive
            pass
    else:
        candidate, problem = _default_spec_path(directory, experiment_id)
        if candidate is None:
            return (
                {
                    "declared": False,
                    "kind": None,
                    "reason": f"{_NO_SPEC_REASON}: {problem}",
                },
                None,
                problem,
            )
    if not candidate.is_file():
        missing = f"no acceptance spec at {candidate}"
        return (
            {
                "declared": False,
                "kind": None,
                "reason": f"{_NO_SPEC_REASON}: {missing}",
            },
            None,
            missing,
        )
    try:
        spec = load_acceptance_spec(candidate)
    except AcceptanceSpecError as exc:
        return (
            {
                "declared": False,
                "kind": None,
                "reason": f"spec_rejected: {exc.reason}: {exc}",
            },
            None,
            f"the acceptance spec at {candidate} was rejected ({exc.reason}): {exc}",
        )
    acceptance = check_acceptance(spec, directory)
    kind = spec.analysis_kind
    analysis: dict[str, Any] = {"declared": kind is not None, "kind": kind}
    if kind is None:
        analysis["reason"] = (
            f"the acceptance spec at {candidate} declares no analysis.kind"
        )
    return analysis, acceptance, None


def _metrics_section(directory: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Return the four result metrics verbatim, or why they are unavailable.

    The envelope belongs to :mod:`pe_sim.summary_metrics`; this view embeds it
    unchanged so the summary and ``run-metrics`` cannot disagree.  A failure
    is reported as ``null`` plus a reason instead of being raised: the other
    sections of the summary are still readable, and refusing the whole view
    would hide them behind one unmeasurable number.
    """

    try:
        return build_summary_metrics(directory), None
    except Exception as exc:  # noqa: BLE001 - the summary must survive a refusal
        return None, f"summary_metrics unavailable: {type(exc).__name__}: {exc}"


def _consistency_section(
    manifest: Mapping[str, Any], sidecar: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Compare documents that record the same fact; list only comparisons made.

    The one comparison this version performs is ``manifest.qualification.level``
    against ``qualification.json``'s ``level``.  When the sidecar is absent the
    comparison did not happen, so ``checked`` stays empty and no issue is
    invented.
    """

    checked: list[str] = []
    issues: list[dict[str, Any]] = []
    recorded = manifest.get("qualification")
    if sidecar is not None and isinstance(recorded, Mapping):
        checked.append("qualification.level")
        manifest_level = recorded.get("level")
        sidecar_level = sidecar.get("level")
        if _normalized_level(manifest_level) != _normalized_level(sidecar_level):
            issues.append(
                {
                    "field": "qualification.level",
                    "manifest": manifest_level,
                    "sidecar": sidecar_level,
                    "source": _QUALIFICATION,
                }
            )
    return {"checked": checked, "issues": issues}


# ---------------------------------------------------------------------------
# The envelope
# ---------------------------------------------------------------------------


def _controller_section(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Report two different facts about the controller, separately.

    A run records a controller id and a *configuration* digest (module + class
    + parameters).  That digest says nothing about the source code: editing the
    controller's body leaves it unchanged.  The source digest therefore comes
    from the pin table, which is compared with **this checkout**.

    So ``declared_hash`` answers "which controller with which parameters",
    while ``code`` answers "does the controller source still match the recorded
    baseline".  ``reviewed`` is a third, independent fact: whether a human
    signed that baseline.  Collapsing them would let a matching baseline read
    as an approval, which it is not.
    """

    baseline = controller_baseline()
    code = {
        "digest": baseline.get("implementation_sha256"),
        "baseline_sha256": baseline.get("baseline_sha256"),
        "solve_path": baseline.get("solve_path"),
        "recorded_at": baseline.get("recorded_at"),
        "recorded_by": baseline.get("recorded_by"),
        "reviewed_digest": baseline.get("reviewed_digest"),
        "reviewed_at": baseline.get("reviewed_at"),
        "reviewer": baseline.get("reviewer"),
        "review_scope": baseline.get("review_scope"),
        "acceptance_ids": baseline.get("acceptance_ids"),
        "review_basis": baseline.get("review_basis"),
        "covered_ids": baseline.get("covered_ids"),
        "wiring_only_ids": baseline.get("wiring_only_ids"),
    }
    controller = manifest.get("controller")
    if not isinstance(controller, Mapping):
        return {
            "id": None,
            "declared_hash": None,
            "pinned": None,
            "reviewed": False,
            "status": "no_controller_recorded",
            "code": code,
            "reason": "the manifest records no controller",
        }
    section: dict[str, Any] = {
        "id": _text(controller.get("id")),
        "declared_hash": _text(controller.get("hash")),
        "status": baseline.get("status"),
        "code": code,
    }
    status = baseline.get("status")
    if status == "not_pinned":
        section.update(
            {
                "pinned": False,
                "reviewed": False,
                "reason": (
                    "reviewed_identities.json records no controller source "
                    "baseline, so there is nothing to compare against"
                ),
            }
        )
    elif status == "drift":
        section.update(
            {
                "pinned": False,
                "reviewed": False,
                "reason": (
                    "the controller sources in this checkout no longer hash to "
                    "the recorded baseline; whatever produced this run cannot be "
                    "confirmed to be the baselined code"
                ),
            }
        )
    elif status == "review_scope_invalid":
        section.update(
            {
                "pinned": True,
                "reviewed": False,
                "reason": (
                    "the sign-off names a controller set the digest cannot cover; "
                    "pi and pid compute in runtime.FakePIController, which is "
                    "outside the controller solve path"
                ),
            }
        )
    elif status == "review_stale":
        signed = baseline.get("reviewed_digest")
        section.update(
            {
                "pinned": True,
                "reviewed": False,
                "reason": (
                    "a human signed the controller sources, but the signed digest "
                    f"({signed}) is not the digest in this checkout "
                    f"({baseline.get('implementation_sha256')}); the approval "
                    "covers different code"
                ),
            }
        )
    elif status == "baseline_only":
        section.update(
            {
                "pinned": True,
                "reviewed": False,
                "reason": (
                    "the controller sources match the recorded baseline, but no "
                    "human review is recorded for that baseline"
                ),
            }
        )
    elif status == "reviewed":
        section.update({"pinned": True, "reviewed": True, "reason": None})
    else:
        section.update(
            {
                "pinned": None,
                "reviewed": False,
                "reason": "the controller source digest could not be computed",
            }
        )
    return section


def build_run_summary(
    run_dir: str | Path, *, spec_path: str | Path | None = None
) -> dict[str, Any]:
    """Aggregate one published run package into ``pe-sim.run-summary.v1``.

    ``spec_path`` optionally names an acceptance spec outside the package;
    when omitted the convention ``<run_dir>/../specs/<experiment_id>.json`` is
    looked up.  Either way the file is read only.

    A path that is not a run package raises
    :class:`pe_sim.inspection.RunInspectionError`; the CLI turns that into the
    shared ``pe-sim.rejection.v1`` envelope.  A *document* that exists but says
    something unexpected is not an error: it becomes ``null`` plus a reason, so
    a partly recorded package is still describable.
    """

    inspection = inspect_run(run_dir)
    directory = Path(inspection.run_dir)

    manifest, manifest_problem = _read_object(directory / _MANIFEST)
    if manifest is None:
        # ``inspect_run`` cannot succeed without a readable manifest, so this is
        # defensive; it still goes through the same rejection path.
        raise RunInspectionError(f"manifest.json is {manifest_problem}")

    sources: list[str] = [_MANIFEST]

    preflight, preflight_problem = _read_object(directory / _PREFLIGHT)
    if preflight is not None:
        sources.append(_PREFLIGHT)
    gates, gates_reason = _gate_rows(preflight, preflight_problem)

    sidecar, _sidecar_problem = _read_object(directory / _QUALIFICATION)
    if sidecar is not None:
        sources.append(_QUALIFICATION)

    claim = inspection.summary.get("claim")
    claim_value = claim if isinstance(claim, Mapping) else None

    safety, safety_reason = _safety_section(manifest)
    analysis, acceptance, acceptance_reason = _spec_sections(
        directory, manifest, spec_path
    )
    # Recomputed from the same documents with the same functions
    # ``check_acceptance`` uses, so the two views cannot disagree.
    sampling = assess_sampling(directory)
    analysis_match = assess_analysis_match(
        analysis.get("kind"), sampling=sampling, inspection=inspection
    )
    metrics, metrics_reason = _metrics_section(directory)

    document: dict[str, Any] = {
        "schema": RUN_SUMMARY_SCHEMA,
        "schema_version": RUN_SUMMARY_SCHEMA_VERSION,
        "is_evidence": False,
        "evidence": _evidence_section(manifest),
        "package": _package_section(inspection, manifest),
        "gates": gates,
        "qualification": _qualification_section(manifest),
        "applicability": _applicability_section(manifest),
        "safety": safety,
        # A controller identity is recorded by every run, but the review pin has
        # no controllers section; this view states that fact instead of leaving
        # the reader to assume the algorithm was reviewed.
        "controller": _controller_section(manifest),
        # The claim is the inspection's own object, copied without re-deriving
        # any input it was built from.
        "claim": claim_value,
        "analysis": analysis,
        "sampling": sampling,
        "analysis_match": analysis_match,
        # Embedded verbatim from ``summary_metrics``; ``metrics_source`` says
        # it is a computed reading rather than a document this view opened.
        "metrics": metrics,
        "metrics_source": _METRICS_SOURCE,
        "acceptance": acceptance,
        "intent": {
            "declared": False,
            "source": None,
            "text": None,
            "reason": _INTENT_REASON,
        },
        "lineage": _lineage_section(directory, manifest),
        "consistency": _consistency_section(manifest, sidecar),
        "sources": sorted(sources),
        "unsupported": None,
    }
    for field in _IDENTITY_FIELDS:
        value = _text(manifest.get(field))
        document[field] = value
        if value is None:
            document[f"{field}_reason"] = f"manifest records no {field}"
    if gates is None:
        document["gates_reason"] = gates_reason
    if safety is None:
        document["safety_reason"] = safety_reason
    if metrics is None:
        document["metrics_reason"] = metrics_reason
    if claim_value is None:
        document["claim_reason"] = "the inspection produced no claim conclusion"
    if acceptance is None:
        document["acceptance_reason"] = acceptance_reason
    return document


# ---------------------------------------------------------------------------
# Human-readable summary
# ---------------------------------------------------------------------------


def _display(value: Any) -> str:
    return value if isinstance(value, str) and value else "<unrecorded>"


def _control_line(controller: Mapping[str, Any]) -> str:
    """Return one short, honest sentence about the controller's standing.

    The full reason lives in the envelope; a terminal reader gets the sentence
    that changes what they should do next.
    """

    status = controller.get("status")
    meaning = CONTROLLER_STATUS_MEANINGS.get(status) if isinstance(status, str) else None
    if meaning is not None:
        return meaning
    if status == "no_controller_recorded":
        return "no controller recorded"
    return f"not reviewed ({_display(status)})"


def _json_text(value: Any) -> str:
    return json.dumps(value, sort_keys=True)


def render_run_summary(document: Mapping[str, Any]) -> str:
    """Render the envelope as a few lines, never as a field dump.

    The first line is always ``run_id | status | evidence | claim conclusion``.
    After it, only the facts a reader must act on are listed: gates that did not
    pass, the reasons the claim was narrowed, the qualification limitations, and
    consistency issues.  Everything else stays in ``--json``.
    """

    claim = document.get("claim")
    conclusion = claim.get("conclusion") if isinstance(claim, Mapping) else None
    lines: list[str] = [
        " | ".join(
            (
                _display(document.get("run_id")),
                _display(document.get("status")),
                _display((document.get("evidence") or {}).get("level")),
                _display(conclusion),
            )
        )
    ]

    gates = document.get("gates")
    if gates is None:
        lines.append(f"gates: not recorded ({document.get('gates_reason') or 'no reason recorded'})")
    else:
        failing = [gate for gate in gates if gate.get("status") != "pass"]
        if failing:
            lines.append(f"gates: {len(gates)} recorded, {len(failing)} not pass")
            lines.extend(
                f"  {_display(gate.get('gate_id'))}: {_display(gate.get('status'))}"
                for gate in failing
            )
        else:
            lines.append(f"gates: {len(gates)} recorded, all pass")

    if isinstance(claim, Mapping) and claim.get("narrowed_by"):
        lines.append("claim narrowed by:")
        lines.extend(f"  - {item}" for item in claim["narrowed_by"])

    acceptance = document.get("acceptance")
    if isinstance(acceptance, Mapping):
        counts = acceptance.get("counts") or {}
        lines.append(
            "acceptance: {0} (pass={1} fail={2} unknown={3})".format(
                _display(acceptance.get("verdict")),
                counts.get("pass", 0),
                counts.get("fail", 0),
                counts.get("unknown", 0),
            )
        )
    else:
        lines.append(
            "acceptance: not checked "
            f"({document.get('acceptance_reason') or 'no reason recorded'})"
        )

    analysis_match = document.get("analysis_match")
    if isinstance(analysis_match, Mapping) and analysis_match.get("declared"):
        if analysis_match.get("verdict") != "pass":
            lines.append(
                "analysis {0}: {1} ({2})".format(
                    _display(analysis_match.get("kind")),
                    _display(analysis_match.get("verdict")),
                    analysis_match.get("reason") or "no reason recorded",
                )
            )

    limitations = (document.get("qualification") or {}).get("limitations")
    if isinstance(limitations, list) and limitations:
        lines.append("qualification limitations:")
        lines.extend(f"  - {item}" for item in limitations)
    elif limitations is None:
        lines.append("qualification limitations: not recorded")

    consistency = document.get("consistency") or {}
    issues = consistency.get("issues") or []
    if issues:
        lines.append("consistency issues:")
        for issue in issues:
            lines.append(
                f"  - {_display(issue.get('field'))}: "
                f"manifest={_json_text(issue.get('manifest'))} "
                f"sidecar={_json_text(issue.get('sidecar'))} "
                f"({_display(issue.get('source'))})"
            )
    else:
        checked = consistency.get("checked") or []
        if checked:
            lines.append(f"consistency: no issues ({len(checked)} field(s) compared)")
        else:
            lines.append("consistency: not compared (no sidecar in this package)")

    # An unreviewed controller is exactly the kind of exception this view exists
    # to surface: the run records an algorithm nobody pinned.
    controller = document.get("controller") or {}
    if controller.get("reviewed") is not True:
        lines.append(
            f"controller: {_display(controller.get('id'))} "
            f"({_control_line(controller)})"
        )

    # The four-line shape above is the human summary; the metric readings are
    # one hint line, never a second rendered section.
    lines.append(
        "metrics: see --json"
        if isinstance(document.get("metrics"), Mapping)
        else "metrics: not available (see --json for the reason)"
    )

    return "\n".join(lines)


__all__ = [
    "RUN_SUMMARY_SCHEMA",
    "RUN_SUMMARY_SCHEMA_VERSION",
    "build_run_summary",
    "render_run_summary",
]
