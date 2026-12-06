"""Inspection report -> checked findings -> draft repair order.

Steps:
1. Ask the model for findings as JSON (fixed schema, enums for damage type and severity).
2. Validate with pydantic. If the JSON is malformed or off-schema, retry once and
   tell the model what was wrong. A second failure is an error, not a guess.
3. Grounding check: every finding must quote words that really appear in the
   report. Findings that don't are kept but flagged, so the supervisor sees them.
4. Build the repair order from the catalog, not from model free text.
Nothing is sent anywhere: the result is a *draft* for a supervisor to approve.
"""
import json
import re

from pydantic import ValidationError

from app.poc.schema import (
    PRIORITY_BY_SEVERITY, REPAIR_CATALOG, SEVERITY_RANK, DamageType, Extraction, Severity,
)

MAX_REPORT_CHARS = 8000

SYSTEM_PROMPT = """You extract damage findings from industrial insulation inspection reports.
Return ONLY a JSON object with this shape:
{"findings": [{"component": str, "location": str, "damage_type": one of %(types)s,
  "severity": one of ["low", "medium", "high"], "evidence": str}], "summary": str}
Rules:
- Only report damage the inspector actually describes. Do not infer damage that is not written.
- "evidence" must be copied word for word from the report.
- Use "other" when no damage type fits. Use "not stated" when the location is not given.
- One finding per distinct damage. If there is no damage, return an empty findings list.
- "summary" is one or two plain sentences for a supervisor.""" % {"types": [t.value for t in DamageType]}


class ExtractionError(RuntimeError):
    pass


def _norm(s):
    return re.sub(r"\s+", " ", s).strip().lower()


def _parse(raw):
    data = json.loads(raw)
    return Extraction.model_validate(data)


def extract(llm, report_text, site="", asset=""):
    report_text = (report_text or "").strip()
    if not report_text:
        raise ExtractionError("the report is empty")
    if len(report_text) > MAX_REPORT_CHARS:
        raise ExtractionError(f"the report is longer than {MAX_REPORT_CHARS} characters; split it up")

    user = f"SITE: {site}\nASSET: {asset}\nREPORT:\n{report_text}"
    raw = llm.complete(SYSTEM_PROMPT, user)
    try:
        extraction = _parse(raw)
        attempts = 1
    except (json.JSONDecodeError, ValidationError) as first_error:
        retry_user = (f"{user}\n\nYour previous answer was not valid for the schema: "
                      f"{str(first_error)[:500]}\nReturn only the corrected JSON object.")
        raw = llm.complete(SYSTEM_PROMPT, retry_user)
        try:
            extraction = _parse(raw)
            attempts = 2
        except (json.JSONDecodeError, ValidationError) as e:
            raise ExtractionError(f"the model returned invalid output twice: {str(e)[:300]}") from e

    warnings = []
    report_norm = _norm(report_text)
    findings = []
    for i, f in enumerate(extraction.findings, start=1):
        grounded = _norm(f.evidence) in report_norm
        if not grounded:
            warnings.append(f"Finding {i}: the quoted evidence does not appear in the report. Check it before approving.")
        findings.append({**f.model_dump(mode="json"), "grounded": grounded})
    if not findings:
        warnings.append("No damage was found. Check the report before approving an empty repair order.")

    return {
        "findings": findings,
        "summary": extraction.summary,
        "repair_order": build_repair_order(findings, site, asset),
        "attempts": attempts,
    }, warnings


def build_repair_order(findings, site="", asset=""):
    actions = []
    for i, f in enumerate(findings, start=1):
        dt = DamageType(f["damage_type"])
        actions.append({
            "finding": i,
            "where": f"{f['component']} — {f['location']}",
            "action": REPAIR_CATALOG[dt],
            "severity": f["severity"],
        })
    worst = max((Severity(f["severity"]) for f in findings), key=SEVERITY_RANK.get, default=None)
    return {
        "site": site,
        "asset": asset,
        "priority": PRIORITY_BY_SEVERITY[worst] if worst else "none",
        "actions": actions,
    }
