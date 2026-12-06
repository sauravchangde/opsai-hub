"""Proof of concept: inspection report -> AI draft -> supervisor review -> approved repair order."""
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for

from app import db
from app.models import InspectionReport
from app.poc.extract import ExtractionError, build_repair_order, extract
from app.poc.llm import LLMError
from app.poc.schema import DamageType, Severity

bp = Blueprint("poc", __name__)

SAMPLES_DIR = Path(__file__).resolve().parents[2] / "samples" / "inspection_reports"
FINDING_FIELDS = ("component", "location", "damage_type", "severity", "evidence")


def _llm():
    return current_app.extensions["llm"]


def samples():
    return {p.stem: p.read_text(encoding="utf-8") for p in sorted(SAMPLES_DIR.glob("*.txt"))}


def create_draft(site, asset, inspector, report_text):
    draft, warnings = extract(_llm(), report_text, site=site, asset=asset)
    rep = InspectionReport(site=site, asset=asset, inspector=inspector, report_text=report_text,
                           ai_draft=draft, warnings=warnings, llm_provider=_llm().name)
    db.session.add(rep)
    db.session.commit()
    return rep


def findings_from_form(form, ai_count):
    """Read the edited findings table. Rows marked 'remove' or left blank are dropped.

    Each kept row records `source`: the index of the AI finding it started from,
    or None for a finding the supervisor added. That makes the AI-vs-approved
    comparison exact instead of a guess.
    """
    findings, errors = [], []
    n = int(form.get("rows", 0))
    for i in range(n):
        if form.get(f"remove_{i}"):
            continue
        row = {k: (form.get(f"{k}_{i}") or "").strip() for k in FINDING_FIELDS}
        if not any(row.values()):
            continue  # the empty "add a finding" row
        if row["damage_type"] not in {d.value for d in DamageType}:
            errors.append(f"row {i + 1}: pick a damage type")
        if row["severity"] not in {s.value for s in Severity}:
            errors.append(f"row {i + 1}: pick a severity")
        if not row["component"] or not row["location"]:
            errors.append(f"row {i + 1}: component and location are required")
        row["source"] = i if i < ai_count else None
        findings.append(row)
    return findings, errors


def approve(rep, findings, reviewer, note=""):
    if rep.status != "draft":
        raise ValueError(f"report is already {rep.status}")
    if not reviewer.strip():
        raise ValueError("reviewer name is required to approve")
    rep.approved = {
        "findings": findings,
        "repair_order": build_repair_order(findings, rep.site, rep.asset),
    }
    rep.status, rep.reviewer, rep.review_note = "approved", reviewer.strip(), note
    rep.reviewed_at = datetime.now(timezone.utc)
    db.session.commit()


def reject(rep, reviewer, note):
    if rep.status != "draft":
        raise ValueError(f"report is already {rep.status}")
    if not reviewer.strip() or not note.strip():
        raise ValueError("reviewer name and a reason are required to reject")
    rep.status, rep.reviewer, rep.review_note = "rejected", reviewer.strip(), note
    rep.reviewed_at = datetime.now(timezone.utc)
    db.session.commit()


def compare(rep):
    """How much did the supervisor change? Compares each AI finding with the row it became."""
    ai = rep.ai_draft.get("findings", [])
    final = (rep.approved or {}).get("findings", [])
    by_source = {f["source"]: f for f in final if f.get("source") is not None}
    kept = edited = removed = 0
    for i, f in enumerate(ai):
        if i not in by_source:
            removed += 1
        elif all(by_source[i][k] == f[k] for k in FINDING_FIELDS):
            kept += 1
        else:
            edited += 1
    added = sum(1 for f in final if f.get("source") is None)
    return {"ai_findings": len(ai), "kept_as_is": kept, "edited": edited, "removed": removed, "added": added}


# ------------------------------------------------------------------- routes

@bp.get("/inspections")
def list_reports():
    reports = db.session.scalars(db.select(InspectionReport).order_by(InspectionReport.created_at.desc())).all()
    reviewed = [r for r in reports if r.status == "approved"]
    totals = {"ai_findings": 0, "kept_as_is": 0, "edited": 0, "removed": 0, "added": 0}
    for r in reviewed:
        for k, v in compare(r).items():
            totals[k] += v
    return render_template("poc/list.html", reports=reports, totals=totals, reviewed=len(reviewed))


@bp.route("/inspections/new", methods=["GET", "POST"])
def new_report():
    error = None
    form = {}
    if request.method == "POST":
        form = request.form
        try:
            rep = create_draft(form.get("site", "").strip(), form.get("asset", "").strip(),
                               form.get("inspector", "").strip(), form.get("report_text", ""))
            return redirect(url_for("poc.review", rep_id=rep.id))
        except (ExtractionError, LLMError) as e:
            error = str(e)
    from app.poc.usage import CappedLLM, calls_today

    llm = _llm()
    usage = {"used": calls_today(), "limit": llm.limit} if isinstance(llm, CappedLLM) else None
    return render_template("poc/new.html", samples=samples(), error=error, form=form,
                           provider=llm.name, usage=usage), (400 if error else 200)


@bp.get("/inspections/<int:rep_id>")
def review(rep_id):
    rep = db.get_or_404(InspectionReport, rep_id)
    return render_template("poc/review.html", rep=rep, damage_types=[d.value for d in DamageType],
                           severities=[s.value for s in Severity],
                           diff=compare(rep) if rep.status == "approved" else None)


@bp.post("/inspections/<int:rep_id>/decision")
def decide(rep_id):
    rep = db.get_or_404(InspectionReport, rep_id)
    reviewer, note = request.form.get("reviewer", ""), request.form.get("note", "")
    try:
        if request.form.get("decision") == "approve":
            findings, errors = findings_from_form(request.form, len(rep.ai_draft.get("findings", [])))
            if errors:
                raise ValueError("; ".join(errors))
            approve(rep, findings, reviewer, note)
            flash("Approved. The repair order is ready to hand to the crew.")
        else:
            reject(rep, reviewer, note)
            flash("Rejected.")
    except ValueError as e:
        flash(f"Not saved: {e}")
    return redirect(url_for("poc.review", rep_id=rep.id))


@bp.post("/api/inspections")
def api_extract():
    payload = request.get_json(silent=True) or {}
    try:
        rep = create_draft(payload.get("site", ""), payload.get("asset", ""), payload.get("inspector", ""),
                           payload.get("report_text", ""))
    except (ExtractionError, LLMError) as e:
        return jsonify({"error": str(e)}), 422
    return jsonify({"id": rep.id, "status": rep.status, "draft": rep.ai_draft, "warnings": rep.warnings}), 201
