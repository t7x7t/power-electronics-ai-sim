"""Small, read-only HTTP service for verified Stage 11 visualization data."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from typing import Any, Mapping
from urllib.parse import parse_qs, unquote, urlsplit

from .change_set import CHANGE_SET_SCHEMA, ChangeSetError, build_change_set
from .claim import CLAIM_SCHEMA
from .inspection import inspect_run
from .outputs import OUTPUT_SCHEMA_VERSION
from .parameter_view import PARAMETER_VIEW_SCHEMA, ParameterViewError, build_parameter_view
from .review import REVIEW_SCHEMA, ReviewError, build_run_review, render_markdown, render_text
from .run_summary import RUN_SUMMARY_SCHEMA, build_run_summary
from .topology import TOPOLOGY_SCHEMA
from .traces import TRACE_SCHEMA_VERSION
from .workbench_export import WorkbenchExportError, load_run_workbench_contracts


SERVICE_SCHEMA = "pe-sim.visualization-service.v1"
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_PLANES = {"topology", "trace", "outputs"}
_CONTRACT_SCHEMAS = {
    "topology": TOPOLOGY_SCHEMA,
    "trace": TRACE_SCHEMA_VERSION,
    "outputs": OUTPUT_SCHEMA_VERSION,
}
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


class VisualizationServiceError(Exception):
    def __init__(self, status: HTTPStatus, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _error(status: HTTPStatus, code: str, message: str) -> VisualizationServiceError:
    return VisualizationServiceError(status, code, message)


def _pair_text(value: Any) -> str | None:
    """Return a recorded string verbatim; anything else is ``None``.

    An empty string is treated as unrecorded: it cannot be shown as a value and
    must not be coerced into a token a reader could mistake for a conclusion.
    """

    return value if isinstance(value, str) and value else None


def _pair_projection(summary: Mapping[str, Any]) -> dict[str, Any]:
    """Copy the conclusion-bearing fields out of one run summary, verbatim.

    This is a projection, never a second reading: every value is the value
    ``build_run_summary`` already produced, so the pairing view cannot
    disagree with the single-run view it is built from.  A field the summary
    does not record stays ``None`` and ``narrowed_by`` stays empty when it is
    not a list; nothing is coerced to ``0``, ``False`` or ``""``, because
    those read as "compared and found empty".
    """

    claim = summary.get("claim")
    claim_map = claim if isinstance(claim, Mapping) else {}
    narrowed = claim_map.get("narrowed_by")
    evidence = summary.get("evidence")
    evidence_map = evidence if isinstance(evidence, Mapping) else {}
    qualification = summary.get("qualification")
    qualification_map = qualification if isinstance(qualification, Mapping) else {}
    acceptance = summary.get("acceptance")
    acceptance_map = acceptance if isinstance(acceptance, Mapping) else {}
    counts = acceptance_map.get("counts")
    package = summary.get("package")
    package_map = package if isinstance(package, Mapping) else {}
    problems = package_map.get("problems")
    return {
        "run_id": _pair_text(summary.get("run_id")),
        "status": _pair_text(summary.get("status")),
        "claim": {
            "conclusion": _pair_text(claim_map.get("conclusion")),
            "narrowed_by": list(narrowed) if isinstance(narrowed, list) else [],
        },
        "evidence": {"level": _pair_text(evidence_map.get("level"))},
        "qualification": {"level": _pair_text(qualification_map.get("level"))},
        "acceptance": {
            "verdict": _pair_text(acceptance_map.get("verdict")),
            "counts": dict(counts) if isinstance(counts, Mapping) else None,
        },
        "acceptance_reason": _pair_text(summary.get("acceptance_reason")),
        # Integrity travels with the conclusion so a reader can see when a
        # side is no longer the package it claims to be -- relevant for the
        # best-effort ``from`` side, which may have been tampered with since.
        "package": {
            "integrity": _pair_text(package_map.get("integrity")),
            "problems": list(problems) if isinstance(problems, list) else [],
        },
    }


def _safe_run_dir(root: Path, run_id: str) -> Path:
    if not _RUN_ID.fullmatch(run_id) or "/" in run_id or "\\" in run_id or run_id in {".", ".."}:
        raise _error(HTTPStatus.BAD_REQUEST, "invalid_run_id", "run_id must be a simple relative identifier")
    raw_candidate = root / run_id
    # Reject the directory entry itself before resolving it.  This prevents a
    # symlink inside the configured root from redirecting reads elsewhere.
    if raw_candidate.is_symlink():
        raise _error(HTTPStatus.NOT_FOUND, "run_not_found", "published run was not found")
    candidate = raw_candidate.resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        raise _error(HTTPStatus.BAD_REQUEST, "invalid_run_id", "run_id escapes the configured runs root")
    if not candidate.is_dir() or candidate.is_symlink():
        raise _error(HTTPStatus.NOT_FOUND, "run_not_found", "published run was not found")
    return candidate


def _verified_run_dir(root: Path, run_id: str) -> Path:
    """Return a run directory only when the package verifies as published.

    ``docs/26`` section 3.2 makes this the precondition of *every* served read:
    a run is served only when its manifest and ``.run-state.json`` identify a
    published run, its artifact index matches the directory, and both recorded
    digests recompute.  ``build_run_summary`` deliberately describes whatever
    it is handed -- ``tests/test_run_summary.py`` requires an invalid package
    to stay describable -- so the gate belongs here, at the HTTP boundary,
    rather than inside the readers, and it applies uniformly instead of only
    on the routes whose reader happens to be strict.
    """

    directory = _safe_run_dir(root, run_id)
    try:
        inspection = inspect_run(directory)
    except (OSError, ValueError) as exc:
        raise _error(HTTPStatus.UNPROCESSABLE_ENTITY, "invalid_run", str(exc)) from exc
    if inspection.status != "ok":
        # The problems are the reader's own recorded reasons; reporting them
        # verbatim keeps "why is this run not served" answerable.
        reason = "; ".join(str(problem) for problem in inspection.problems)
        raise _error(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "invalid_run",
            reason or "run package did not verify as published",
        )
    return directory


def _published_runs(root: Path) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    if not root.is_dir():
        return result
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.is_symlink() or not _RUN_ID.fullmatch(child.name):
            continue
        try:
            contracts = load_run_workbench_contracts(child)
        except (WorkbenchExportError, OSError, ValueError):
            continue
        # Discovery must only advertise IDs that address their own directory.
        # This prevents a malformed package from returning an unrouteable
        # manifest identity.
        if contracts.run_id != child.name:
            continue
        result.append({
            "run_id": contracts.run_id,
            "manifest_sha256": contracts.manifest_sha256,
            "package_sha256": contracts.package_sha256,
            "planes": sorted(_PLANES),
        })
    return result


def create_server(runs_root: str | Path, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    """Create a server; request handling is read-only and scoped to runs_root."""
    if host.strip().lower() not in _LOOPBACK_HOSTS:
        raise ValueError("visualization service may bind only to a loopback host")
    root = Path(runs_root).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"runs root does not exist or is not a directory: {root}")

    class Handler(BaseHTTPRequestHandler):
        server_version = "pe-sim-visualization/1"

        def _cors_origin(self) -> str | None:
            origin = self.headers.get("Origin")
            if not origin:
                return None
            parsed = urlsplit(origin)
            if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
                return None
            if parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
                return None
            return origin

        def _send(
            self,
            status: HTTPStatus,
            payload: Any = None,
            *,
            body: bytes | None = None,
            content_type: str = "application/json; charset=utf-8",
        ) -> None:
            # Existing JSON call sites pass only ``payload``; the default
            # content type keeps their bytes unchanged.
            body = _json_bytes(payload) if body is None else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Vary", "Origin")
            origin = self._cors_origin()
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _handle_error(self, exc: VisualizationServiceError) -> None:
            self._send(exc.status, {"schema_version": SERVICE_SCHEMA, "error": {"code": exc.code, "message": exc.message}})

        def do_POST(self) -> None:  # noqa: N802
            self._handle_error(_error(HTTPStatus.METHOD_NOT_ALLOWED, "read_only", "the visualization service is read-only"))

        def do_PUT(self) -> None:  # noqa: N802
            self._handle_error(_error(HTTPStatus.METHOD_NOT_ALLOWED, "read_only", "the visualization service is read-only"))

        def do_DELETE(self) -> None:  # noqa: N802
            self._handle_error(_error(HTTPStatus.METHOD_NOT_ALLOWED, "read_only", "the visualization service is read-only"))

        def do_OPTIONS(self) -> None:  # noqa: N802
            requested_method = self.headers.get("Access-Control-Request-Method", "GET").upper()
            if requested_method != "GET":
                self._handle_error(_error(HTTPStatus.METHOD_NOT_ALLOWED, "read_only", "only GET is permitted"))
                return
            # A preflight response is harmless for non-loopback origins but
            # deliberately omits ACAO, so browsers cannot use it cross-site.
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Vary", "Origin")
            origin = self._cors_origin()
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            try:
                self._get()
            except VisualizationServiceError as exc:
                self._handle_error(exc)
            except (OSError, ValueError, WorkbenchExportError) as exc:
                self._handle_error(_error(HTTPStatus.UNPROCESSABLE_ENTITY, "invalid_run", str(exc)))

        def _get(self) -> None:
            path = urlsplit(self.path).path
            if path == "/health":
                self._send(HTTPStatus.OK, {"schema_version": SERVICE_SCHEMA, "status": "ok", "read_only": True})
                return
            if path == "/v1/discovery":
                self._send(HTTPStatus.OK, {
                    "schema_version": SERVICE_SCHEMA,
                    "read_only": True,
                    "contract_schemas": _CONTRACT_SCHEMAS,
                    "inspection_schemas": {
                        "change_set": CHANGE_SET_SCHEMA,
                        "parameters": PARAMETER_VIEW_SCHEMA,
                        "claim": CLAIM_SCHEMA,
                        "review": REVIEW_SCHEMA,
                        "summary": RUN_SUMMARY_SCHEMA,
                    },
                    "runs": _published_runs(root),
                })
                return
            parts = path.split("/")
            if len(parts) == 5 and parts[:3] == ["", "v1", "runs"] and parts[4] == "parameters":
                # Inspection surface: projected from the published manifest on
                # demand and never written back into the package.
                run_id = unquote(parts[3])
                try:
                    view = build_parameter_view(_safe_run_dir(root, run_id))
                except ParameterViewError as exc:
                    raise _error(HTTPStatus.UNPROCESSABLE_ENTITY, "invalid_run", str(exc)) from exc
                if view["run"]["run_id"] != run_id:
                    raise _error(HTTPStatus.NOT_FOUND, "run_not_found", "published run was not found")
                self._send(HTTPStatus.OK, view)
                return
            if len(parts) == 5 and parts[:3] == ["", "v1", "runs"] and parts[4] == "review":
                # Reading surface: rebuilt from the package on demand and
                # never written back.  Only the rendering is selectable; the
                # underlying review document is the same for every format.
                run_id = unquote(parts[3])
                try:
                    review = build_run_review(_safe_run_dir(root, run_id))
                except ReviewError as exc:
                    raise _error(HTTPStatus.UNPROCESSABLE_ENTITY, "invalid_run", str(exc)) from exc
                if review["run_id"] != run_id:
                    raise _error(HTTPStatus.NOT_FOUND, "run_not_found", "published run was not found")
                requested = parse_qs(urlsplit(self.path).query, keep_blank_values=True).get("format", ["text"])[-1]
                try:
                    if requested == "text":
                        self._send(
                            HTTPStatus.OK,
                            body=render_text(review).encode("utf-8"),
                            content_type="text/plain; charset=utf-8",
                        )
                    elif requested == "markdown":
                        self._send(
                            HTTPStatus.OK,
                            body=render_markdown(review).encode("utf-8"),
                            content_type="text/markdown; charset=utf-8",
                        )
                    elif requested == "json":
                        self._send(HTTPStatus.OK, review)
                    else:
                        raise _error(
                            HTTPStatus.BAD_REQUEST,
                            "invalid_request",
                            "format must be one of text, markdown, json",
                        )
                except ReviewError as exc:
                    raise _error(HTTPStatus.UNPROCESSABLE_ENTITY, "invalid_run", str(exc)) from exc
                return
            if len(parts) == 5 and parts[:3] == ["", "v1", "runs"] and parts[4] == "summary":
                # Reading surface: the documented run-summary envelope, built
                # from an already published package.  ``_verified_run_dir``
                # answers ``422 invalid_run`` for anything that is not one, so
                # a tampered or still-running package is never described as if
                # it were a published record.  Nothing is written.
                run_id = unquote(parts[3])
                summary = build_run_summary(_verified_run_dir(root, run_id))
                if summary.get("run_id") != run_id:
                    raise _error(HTTPStatus.NOT_FOUND, "run_not_found", "published run was not found")
                self._send(HTTPStatus.OK, summary)
                return
            if len(parts) == 5 and parts[:3] == ["", "v1", "runs"] and parts[4] == "change-set":
                # Pairing surface: the read-only ``pe-sim.change-set.v1``
                # envelope, with the ``from`` side paired automatically against
                # the most recent earlier sibling run of the same experiment.
                # ``ChangeSetError`` subclasses ``ValueError``, so it is
                # converted here on purpose: the generic handler in ``do_GET``
                # would answer ``422 invalid_run``, which is the wrong meaning
                # for "there is nothing to compare against".
                run_id = unquote(parts[3])
                try:
                    change_set = build_change_set(_verified_run_dir(root, run_id))
                except ChangeSetError as exc:
                    raise _error(HTTPStatus.CONFLICT, "no_previous_run", str(exc)) from exc
                if change_set["to"]["run_id"] != run_id:
                    raise _error(HTTPStatus.NOT_FOUND, "run_not_found", "published run was not found")
                self._send(HTTPStatus.OK, change_set)
                return
            if len(parts) == 5 and parts[:3] == ["", "v1", "runs"] and parts[4] == "pair":
                # Pairing surface: the change set plus one verbatim projection
                # of each side's recorded conclusion.  The ``to`` side stays
                # strict, so an unreadable current package keeps the shared
                # ``422 invalid_run`` meaning; the ``from`` side is best-effort
                # on purpose, because a previous package that has since become
                # unreadable is a fact this view can state in ``from_reason``
                # rather than a reason to fail the whole read.  Both sides pass
                # the publication gate, so no conclusion is ever projected out
                # of a package that does not verify.
                run_id = unquote(parts[3])
                run_dir = _verified_run_dir(root, run_id)
                try:
                    change_set = build_change_set(run_dir)
                except ChangeSetError as exc:
                    raise _error(HTTPStatus.CONFLICT, "no_previous_run", str(exc)) from exc
                if change_set["to"]["run_id"] != run_id:
                    raise _error(HTTPStatus.NOT_FOUND, "run_not_found", "published run was not found")
                to_summary = build_run_summary(run_dir)
                from_run_id = change_set["from"]["run_id"]
                from_summary: Mapping[str, Any] | None = None
                from_reason: str | None = None
                if not isinstance(from_run_id, str) or not from_run_id:
                    from_reason = "the paired previous run records no run_id"
                else:
                    try:
                        from_summary = build_run_summary(
                            _verified_run_dir(root, from_run_id)
                        )
                    except (OSError, ValueError, VisualizationServiceError) as exc:
                        from_reason = str(exc)
                self._send(HTTPStatus.OK, {
                    "schema_version": SERVICE_SCHEMA,
                    "plane": "pair",
                    "is_evidence": False,
                    "change": change_set,
                    "sides": {
                        "from": None if from_summary is None else _pair_projection(from_summary),
                        "to": _pair_projection(to_summary),
                        "from_reason": from_reason,
                    },
                })
                return
            if len(parts) == 5 and parts[:3] == ["", "v1", "runs"] and parts[4] in _PLANES:
                run_id = unquote(parts[3])
                contracts = load_run_workbench_contracts(_safe_run_dir(root, run_id))
                if contracts.run_id != run_id:
                    raise _error(HTTPStatus.NOT_FOUND, "run_not_found", "published run was not found")
                payload = contracts.to_dict()[parts[4]]
                self._send(HTTPStatus.OK, payload)
                return
            raise _error(HTTPStatus.NOT_FOUND, "unknown_route", "route is not available")

        def log_message(self, format: str, *args: Any) -> None:
            return

    return ThreadingHTTPServer((host, port), Handler)


def serve(runs_root: str | Path, host: str = "127.0.0.1", port: int = 8765) -> None:
    server = create_server(runs_root, host, port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


__all__ = ["SERVICE_SCHEMA", "VisualizationServiceError", "create_server", "serve"]
