"""Read approved Nimbus audit rules from Ontology Studio's integration API.

Audit rules are owned by the ontology. If it is not configured, unavailable, or
returns an incomplete or malformed approved release, no audit rule is evaluated:
``audit_controls()`` raises ``AuditRulesUnavailable`` and callers fail closed.
"""

import asyncio
import json
import logging
import os
from datetime import UTC, datetime

import httpx

from integrations.ontology.audit_controls import (
    AuditControls,
    AuditRulesUnavailable,
    parse_controls,
)

RULE_CODES = frozenset(
    {
        "NSA-EVIDENCE-REQUIRED",
        "NSA-APPROVAL-BOUND",
        "NSA-VALIDATION-CLOSE",
        "NSA-FINANCIAL-DETERMINISM",
        "NSA-SOURCE-LINEAGE",
        "NSA-TRANSACTION-AMOUNT-SIGN",
        "NSA-TRANSACTION-CURRENCY",
        "NSA-SOURCE-UNIQUE",
        "NSA-POS-CONTROL-COMPLETE",
        "NSA-SETTLEMENT-MATCH",
        "NSA-REFUND-CONFIRMATION",
        "NSA-BANK-RECONCILIATION",
        "NSA-GL-RECONCILIATION",
        "NSA-STALE-EVIDENCE",
        "NSA-ACTION-IDEMPOTENCY",
        "NSA-CLOSE-ELIGIBILITY",
        "NSA-APPROVAL-AUTHORITY",
    }
)
logger = logging.getLogger(__name__)
REFRESH_INTERVAL_SECONDS = float(os.getenv("NIMBUS_ONTOLOGY_REFRESH_SECONDS", "300"))
MAX_ONTOLOGY_RESPONSE_BYTES = 2 * 1024 * 1024
ONTOLOGY_RESPONSE_CHUNK_BYTES = 64 * 1024


async def read_json_response(response: httpx.Response) -> dict:
    """Read and decode one Ontology page without buffering an unbounded response."""
    content_length = response.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except ValueError as exc:
            raise ValueError("Ontology response has an invalid content length") from exc
        if declared_length < 0 or declared_length > MAX_ONTOLOGY_RESPONSE_BYTES:
            raise ValueError(
                f"Ontology response exceeds the {MAX_ONTOLOGY_RESPONSE_BYTES:,}-byte limit"
            )

    body = bytearray()
    async for chunk in response.aiter_bytes(ONTOLOGY_RESPONSE_CHUNK_BYTES):
        if len(body) + len(chunk) > MAX_ONTOLOGY_RESPONSE_BYTES:
            raise ValueError(
                f"Ontology response exceeds the {MAX_ONTOLOGY_RESPONSE_BYTES:,}-byte limit"
            )
        body.extend(chunk)
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("Ontology response is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("Ontology response must be a JSON object")
    return payload


class OntologyIntegration:
    """An atomic, release-pinned view of the existing Ontology Studio workspace.

    Definitions are context, never executable code or a substitute for local gates.
    A failed refresh invalidates the active view, including revoked credentials.
    """

    SECTIONS = ("business-rules", "entities", "relationships", "metrics", "glossary", "workflows")

    def __init__(self):
        self._lock = asyncio.Lock()
        self.last_checked_at = None
        self.last_success_at = None
        self.last_error = None
        self.rule_codes = frozenset()
        self._snapshot = None
        self._controls: AuditControls | None = None

    def audit_controls(self) -> AuditControls:
        """The audit rules of the current approved release, or raise: never a built-in default."""
        if not self.configured:
            raise AuditRulesUnavailable("Ontology Studio is not configured")
        if self._controls is None or self._snapshot is None:
            raise AuditRulesUnavailable(
                self.last_error or "No approved ontology release has been loaded"
            )
        return self._controls

    @property
    def has_release(self) -> bool:
        """True when an approved release and its audit controls are loaded in this process."""
        return self._controls is not None and self._snapshot is not None

    @property
    def release_id(self):
        return (self.provenance().get("ontology") or {}).get("releaseId")

    @property
    def configured(self) -> bool:
        return bool(os.getenv("NIMBUS_ONTOLOGY_API_URL") and os.getenv("NIMBUS_ONTOLOGY_API_KEY"))

    def context(self) -> dict:
        from copy import deepcopy

        if not self.configured or self._snapshot is None:
            return {"source": "built-in-fallback", "ontology": None, "definitions": {}}
        return deepcopy(self._snapshot)

    def provenance(self) -> dict:
        context = self.context()
        return {"source": context["source"], "ontology": context["ontology"]}

    def status(self) -> dict:
        context = self.context()
        codes = self.rule_codes if context["ontology"] else frozenset()
        return {
            "configured": self.configured,
            "endpoint_configured": bool(os.getenv("NIMBUS_ONTOLOGY_API_URL")),
            "credential_configured": bool(os.getenv("NIMBUS_ONTOLOGY_API_KEY")),
            **self.provenance(),
            "last_checked_at": self.last_checked_at,
            "last_success_at": self.last_success_at,
            "last_error": self.last_error,
            "approved_rule_codes": sorted(codes),
            "expected_rule_codes": sorted(RULE_CODES),
            "missing_rule_codes": sorted(RULE_CODES - codes),
            "audit_rules_ready": self._controls is not None and bool(context["ontology"]),
            "audit_rule_counts": {
                "store_day_total": len(self._controls.total_rules),
                "transaction_field": len(self._controls.transaction_rules),
                "register_event_count": len(self._controls.register_event_rules),
            }
            if self._controls is not None and context["ontology"]
            else None,
            "ready": bool(context["ontology"])
            and RULE_CODES <= codes
            and self._controls is not None,
            "definition_counts": {k: len(v) for k, v in context["definitions"].items()},
        }

    @staticmethod
    def _release(payload):
        if not isinstance(payload, dict):
            raise ValueError("Expected ontology envelope")
        meta = payload.get("ontology")
        if (
            not isinstance(meta, dict)
            or meta.get("approved") is not True
            or not meta.get("workspaceId")
            or not meta.get("releaseId")
            or not meta.get("contentHash")
            or meta.get("releaseHash") != meta["contentHash"]
        ):
            raise ValueError("An unchanged approved release is required")
        return meta

    async def refresh(self, client=None) -> frozenset[str]:
        async with self._lock:
            self.last_checked_at = datetime.now(UTC)
            if not self.configured:
                self._snapshot, self.rule_codes, self._controls = None, frozenset(), None
                missing = [
                    name
                    for name in ("NIMBUS_ONTOLOGY_API_URL", "NIMBUS_ONTOLOGY_API_KEY")
                    if not os.getenv(name)
                ]
                self.last_error = "Missing configuration: " + ", ".join(missing)
                return self.rule_codes
            try:
                if client is None:
                    async with httpx.AsyncClient(timeout=10.0) as owned:
                        snapshot = await asyncio.wait_for(self._read(owned), timeout=30)
                else:
                    snapshot = await asyncio.wait_for(self._read(client), timeout=30)
                codes = frozenset(
                    r.get("ruleCode")
                    for r in snapshot["definitions"]["business-rules"]
                    if r.get("ruleCode") in RULE_CODES
                )
                if not RULE_CODES <= codes:
                    raise ValueError("Approved release is missing required Sales Audit controls")
                controls = parse_controls(
                    snapshot["ontology"].get("releaseId"),
                    snapshot["definitions"]["business-rules"],
                    snapshot["ontology"].get("version"),
                )
                self._snapshot, self.rule_codes, self._controls = snapshot, codes, controls
                self.last_success_at = datetime.now(UTC)
                self.last_error = None
            except (
                TimeoutError,
                httpx.HTTPError,
                ValueError,
                TypeError,
                KeyError,
                AuditRulesUnavailable,
            ) as exc:
                self._snapshot, self.rule_codes, self._controls = None, frozenset(), None
                self.last_error = f"Ontology context refresh failed: {exc.__class__.__name__}"
                if isinstance(exc, AuditRulesUnavailable):
                    self.last_error += f": {exc}"
            return self.rule_codes

    async def _read(self, client):
        base = os.environ["NIMBUS_ONTOLOGY_API_URL"].rstrip("/")
        headers = {"Authorization": f"Bearer {os.environ['NIMBUS_ONTOLOGY_API_KEY']}"}
        release, sections = None, {}
        for section in self.SECTIONS:
            rows, cursor, seen = [], None, set()
            for _ in range(100):
                params = {"limit": 100, "requireApproved": "true"}
                if release:
                    params["releaseId"] = release["releaseId"]
                if cursor:
                    params["cursor"] = cursor
                async with client.stream(
                    "GET", f"{base}/{section}", headers=headers, params=params
                ) as response:
                    response.raise_for_status()
                    payload = await read_json_response(response)
                meta = self._release(payload)
                if release and any(
                    meta.get(k) != release.get(k)
                    for k in ("workspaceId", "releaseId", "contentHash", "releaseHash", "version")
                ):
                    raise ValueError("Ontology release changed during retrieval")
                release = release or meta
                page = payload.get("data")
                if not isinstance(page, list) or any(not isinstance(r, dict) for r in page):
                    raise ValueError("Expected definition list")
                rows.extend(page)
                pagination = payload.get("pagination", {})
                if not isinstance(pagination, dict):
                    raise ValueError("Invalid pagination")
                cursor = pagination.get("nextCursor")
                if cursor is None:
                    break
                if not isinstance(cursor, str) or not cursor or cursor in seen:
                    raise ValueError("Invalid pagination cursor")
                seen.add(cursor)
            else:
                raise ValueError("Ontology pagination limit exceeded")
            sections[section] = rows
        return {"source": "ontology-integration", "ontology": release, "definitions": sections}


integration = OntologyIntegration()


async def refresh_loop(target=None, interval: float | None = None) -> None:
    """Re-read the approved release on a timer, so a newly approved release takes effect without a restart.

    A failed read invalidates the active view (audits fail closed) and the next tick tries again.
    """
    target = target or integration
    interval = REFRESH_INTERVAL_SECONDS if interval is None else interval
    previous = None
    while True:
        await asyncio.sleep(interval)
        try:
            await target.refresh()
            release = (target.provenance().get("ontology") or {}).get("releaseId")
            if release != previous:
                logger.info("Ontology release in use: %s", release)
                previous = release
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Ontology refresh failed")


def refresh_loop_enabled() -> bool:
    return os.getenv("NIMBUS_SCHEDULER", "1") != "0" and REFRESH_INTERVAL_SECONDS > 0
