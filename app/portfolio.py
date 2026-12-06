"""AI use-case portfolio: submit ideas, score them, move them through stages."""
from collections import Counter

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for

from app import db, scoring
from app.models import STATUSES, TRANSITIONS, UseCase, UseCaseEvent

bp = Blueprint("portfolio", __name__)

ACTIVE = ("idea", "proof_of_concept", "pilot", "rollout")
TEXT_FIELDS = ("title", "problem", "business_unit", "process", "data_available", "owner", "submitted_by")
REQUIRED_TEXT = ("title", "problem", "business_unit", "process")


class ValidationError(ValueError):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


# ----------------------------------------------------------------- services

def _weights():
    return current_app.extensions["weights"]


def parse_form(form):
    """Validate a submitted use case. Returns clean data or raises ValidationError."""
    data, errors = {}, []
    for f in TEXT_FIELDS:
        data[f] = (form.get(f) or "").strip()
    for f in REQUIRED_TEXT:
        if not data[f]:
            errors.append(f"{f.replace('_', ' ')} is required")
    for f in scoring.RATING_FIELDS:
        try:
            v = int(form.get(f, ""))
            if not 1 <= v <= 5:
                raise ValueError
            data[f] = v
        except (TypeError, ValueError):
            errors.append(f"{f.replace('_', ' ')} must be a rating from 1 to 5")
    if errors:
        raise ValidationError(errors)
    return data


def apply_scores(uc):
    for k, v in scoring.score(uc.ratings(), _weights()).items():
        setattr(uc, k, v)


def create_use_case(data, actor=""):
    uc = UseCase(**data, status="idea")
    apply_scores(uc)
    uc.history.append(UseCaseEvent(kind="created", to_value=f"priority {uc.priority_score}",
                                   actor=actor or data.get("submitted_by", "")))
    db.session.add(uc)
    db.session.commit()
    return uc


def rescore_use_case(uc, ratings, actor="", note=""):
    before = uc.priority_score
    for f in scoring.RATING_FIELDS:
        setattr(uc, f, ratings[f])
    apply_scores(uc)
    uc.history.append(UseCaseEvent(kind="rescored", from_value=f"priority {before}",
                                   to_value=f"priority {uc.priority_score}", actor=actor, note=note))
    db.session.commit()
    return uc


def change_status(uc, new_status, actor="", note=""):
    if new_status not in STATUSES:
        raise ValidationError([f"unknown status '{new_status}'"])
    if new_status not in TRANSITIONS[uc.status]:
        raise ValidationError([f"can't move from {uc.status} to {new_status}"])
    if new_status in ("on_hold", "rejected") and not note.strip():
        raise ValidationError(["a note is required when putting a use case on hold or rejecting it"])
    uc.history.append(UseCaseEvent(kind="status", from_value=uc.status, to_value=new_status,
                                   actor=actor, note=note))
    uc.status = new_status
    db.session.commit()
    return uc


def ranked(status=None, business_unit=None):
    q = db.select(UseCase)
    if status:
        q = q.where(UseCase.status == status)
    if business_unit:
        q = q.where(UseCase.business_unit == business_unit)
    q = q.order_by(UseCase.priority_score.desc(), UseCase.created_at)
    return db.session.scalars(q).all()


def to_dict(uc):
    return {
        "id": uc.id, "title": uc.title, "business_unit": uc.business_unit, "process": uc.process,
        "status": uc.status, "owner": uc.owner, "value_score": uc.value_score,
        "effort_score": uc.effort_score, "priority_score": uc.priority_score, "quadrant": uc.quadrant,
        "ratings": uc.ratings(),
    }


# ------------------------------------------------------------------- routes

@bp.get("/use-cases")
def list_use_cases():
    status = request.args.get("status") or None
    bu = request.args.get("business_unit") or None
    items = ranked(status, bu)
    units = sorted({u for (u,) in db.session.execute(db.select(UseCase.business_unit).distinct())})
    return render_template("use_cases.html", items=items, statuses=STATUSES, units=units,
                           status=status, business_unit=bu)


@bp.route("/use-cases/new", methods=["GET", "POST"])
def new_use_case():
    errors, form = [], {}
    if request.method == "POST":
        form = request.form
        try:
            uc = create_use_case(parse_form(form))
            flash(f"Submitted. Priority score {uc.priority_score} ({uc.quadrant}).")
            return redirect(url_for("portfolio.detail", uc_id=uc.id))
        except ValidationError as e:
            errors = e.errors
    return render_template("use_case_form.html", errors=errors, form=form,
                           rating_fields=scoring.RATING_FIELDS), (400 if errors else 200)


@bp.get("/use-cases/<int:uc_id>")
def detail(uc_id):
    uc = db.get_or_404(UseCase, uc_id)
    return render_template("use_case_detail.html", uc=uc,
                           breakdown=scoring.explain(uc.ratings(), _weights()),
                           next_statuses=sorted(TRANSITIONS[uc.status]),
                           rating_fields=scoring.RATING_FIELDS)


@bp.post("/use-cases/<int:uc_id>/rescore")
def rescore(uc_id):
    uc = db.get_or_404(UseCase, uc_id)
    try:
        data = parse_form({**{f: getattr(uc, f) for f in ("title", "problem", "business_unit", "process")},
                           **request.form})
        rescore_use_case(uc, data, actor=request.form.get("actor", ""), note=request.form.get("note", ""))
        flash(f"Rescored. Priority is now {uc.priority_score}.")
    except ValidationError as e:
        flash("Not rescored: " + "; ".join(e.errors))
    return redirect(url_for("portfolio.detail", uc_id=uc.id))


@bp.post("/use-cases/<int:uc_id>/status")
def status(uc_id):
    uc = db.get_or_404(UseCase, uc_id)
    try:
        change_status(uc, request.form.get("status", ""), actor=request.form.get("actor", ""),
                      note=request.form.get("note", ""))
        flash(f"Moved to {uc.status.replace('_', ' ')}.")
    except ValidationError as e:
        flash("Not moved: " + "; ".join(e.errors))
    return redirect(url_for("portfolio.detail", uc_id=uc.id))


@bp.get("/steering")
def steering():
    """One page for the AI steering committee: top items, pipeline, open decisions."""
    active = [u for u in ranked() if u.status in ACTIVE]
    counts = Counter(u.status for u in ranked())
    decisions = [u for u in active if u.status in ("idea", "proof_of_concept", "pilot")][:10]
    by_quadrant = {q: [u for u in active if u.quadrant == q] for q in scoring.QUADRANTS.values()}
    return render_template("steering.html", top=active[:5], counts=counts, statuses=STATUSES,
                           decisions=decisions, by_quadrant=by_quadrant, weights=_weights())


@bp.get("/api/use-cases")
def api_list():
    return jsonify([to_dict(u) for u in ranked(request.args.get("status"), request.args.get("business_unit"))])


@bp.post("/api/use-cases")
def api_create():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        abort(400, "expected a JSON object")
    try:
        uc = create_use_case(parse_form({k: str(v) for k, v in payload.items()}))
    except ValidationError as e:
        return jsonify({"errors": e.errors}), 400
    return jsonify(to_dict(uc)), 201
