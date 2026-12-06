from app import create_app, db
from app.models import InspectionReport
from tests.conftest import ScriptedLLM
from tests.test_extract import GOOD, REPORT


def _make_app():
    return create_app("app.config.TestConfig", llm=ScriptedLLM(GOOD, GOOD, GOOD))


def _review_form(rows, **extra):
    form = {"rows": str(len(rows) + 1), "reviewer": "Supervisor A", "decision": "approve", **extra}
    for i, f in enumerate(rows):
        for k, v in f.items():
            form[f"{k}_{i}"] = v
    return form


def test_draft_then_supervisor_edits_and_approves():
    app = _make_app()
    c = app.test_client()
    r = c.post("/inspections/new", data={"site": "Refinery", "asset": "Line 6", "report_text": REPORT})
    assert r.status_code == 302
    with app.app_context():
        rep = db.session.scalar(db.select(InspectionReport))
        assert rep.status == "draft" and rep.approved is None

    edited = dict(GOOD["findings"][1], severity="medium")         # supervisor downgrades severity
    added = {"component": "valve", "location": "drain", "damage_type": "sealing_failure",
             "severity": "low", "evidence": "seen on site"}       # finding the model missed
    form = _review_form([GOOD["findings"][0], edited])
    form["remove_0"] = "on"                                         # first finding removed
    for k, v in added.items():
        form[f"{k}_2"] = v
    form["rows"] = "3"
    assert c.post(f"/inspections/{rep.id}/decision", data=form).status_code == 302

    with app.app_context():
        rep = db.session.get(InspectionReport, rep.id)
        assert rep.status == "approved" and rep.reviewer == "Supervisor A"
        assert rep.ai_draft["findings"][0]["damage_type"] == "damaged_cladding"   # AI draft kept untouched
        order = rep.approved["repair_order"]
        assert order["priority"] == "P2" and len(order["actions"]) == 2
        from app.poc.routes import compare
        assert compare(rep) == {"ai_findings": 2, "kept_as_is": 0, "edited": 1, "removed": 1, "added": 1}


def test_approval_needs_a_name_and_happens_once():
    app = _make_app()
    c = app.test_client()
    c.post("/inspections/new", data={"site": "S", "asset": "A", "report_text": REPORT})
    form = _review_form(GOOD["findings"])
    c.post("/inspections/1/decision", data={**form, "reviewer": ""})
    with app.app_context():
        assert db.session.get(InspectionReport, 1).status == "draft"
    c.post("/inspections/1/decision", data=form)
    r = c.post("/inspections/1/decision", data=form, follow_redirects=True)
    assert b"already approved" in r.data


def test_reject_needs_a_reason():
    app = _make_app()
    c = app.test_client()
    c.post("/inspections/new", data={"site": "S", "asset": "A", "report_text": REPORT})
    c.post("/inspections/1/decision", data={"decision": "reject", "reviewer": "Sup", "note": ""})
    with app.app_context():
        assert db.session.get(InspectionReport, 1).status == "draft"
    c.post("/inspections/1/decision", data={"decision": "reject", "reviewer": "Sup", "note": "wrong asset"})
    with app.app_context():
        assert db.session.get(InspectionReport, 1).status == "rejected"


def test_bad_model_output_shows_an_error_and_saves_nothing():
    app = create_app("app.config.TestConfig", llm=ScriptedLLM("nope", "still nope"))
    c = app.test_client()
    r = c.post("/inspections/new", data={"site": "S", "asset": "A", "report_text": REPORT})
    assert r.status_code == 400 and b"invalid output twice" in r.data
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(InspectionReport.id))) == 0


def test_api_returns_draft_and_warnings():
    app = _make_app()
    r = app.test_client().post("/api/inspections", json={"site": "S", "asset": "A", "report_text": REPORT})
    body = r.get_json()
    assert r.status_code == 201 and body["status"] == "draft" and body["warnings"] == []
