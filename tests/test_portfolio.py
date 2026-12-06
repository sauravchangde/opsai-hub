import pytest

from app import db
from app.models import UseCase
from app.portfolio import ValidationError, change_status
from tests.conftest import GOOD_FORM


def _uc(app, title):
    with app.app_context():
        return db.session.scalar(db.select(UseCase).where(UseCase.title == title))


def test_submit_scores_and_records_history(app, client):
    r = client.post("/use-cases/new", data=GOOD_FORM)
    assert r.status_code == 302
    with app.app_context():
        uc = db.session.scalar(db.select(UseCase))
        assert uc.status == "idea" and uc.priority_score == 74.5 and uc.quadrant == "Quick win"
        assert [e.kind for e in uc.history] == ["created"]


def test_missing_fields_and_bad_ratings_are_rejected(client):
    r = client.post("/use-cases/new", data={**GOOD_FORM, "title": "", "risk": "9"})
    assert r.status_code == 400
    assert b"title is required" in r.data and b"risk must be a rating from 1 to 5" in r.data


def test_list_is_ranked_by_priority(client):
    client.post("/use-cases/new", data={**GOOD_FORM, "title": "Low", "time_cost_saving": "1", "safety_impact": "1"})
    client.post("/use-cases/new", data={**GOOD_FORM, "title": "High"})
    titles = [u["title"] for u in client.get("/api/use-cases").get_json()]
    assert titles == ["High", "Low"]


def test_status_moves_follow_the_allowed_path(app, client):
    client.post("/use-cases/new", data=GOOD_FORM)
    with app.app_context():
        uc = db.session.scalar(db.select(UseCase))
        with pytest.raises(ValidationError, match="can't move from idea to rollout"):
            change_status(uc, "rollout")
        with pytest.raises(ValidationError, match="note is required"):
            change_status(uc, "rejected")
        change_status(uc, "proof_of_concept", actor="steerco")
        change_status(uc, "pilot", actor="steerco")
        assert uc.status == "pilot"
        assert [(e.from_value, e.to_value) for e in uc.history if e.kind == "status"] == [
            ("idea", "proof_of_concept"), ("proof_of_concept", "pilot")]


def test_rescore_updates_priority_and_logs_why(app, client):
    client.post("/use-cases/new", data=GOOD_FORM)
    uc_id = _uc(app, GOOD_FORM["title"]).id
    r = client.post(f"/use-cases/{uc_id}/rescore", data={**GOOD_FORM, "data_readiness_gap": "5", "note": "data is in paper files"})
    assert r.status_code == 302
    with app.app_context():
        uc = db.session.get(UseCase, uc_id)
        assert uc.priority_score < 74.5
        last = uc.history[-1]
        assert last.kind == "rescored" and last.note == "data is in paper files"


def test_api_create_validates(client):
    assert client.post("/api/use-cases", json={"title": "x"}).status_code == 400
    r = client.post("/api/use-cases", json={**GOOD_FORM, "risk": 1})
    assert r.status_code == 201 and r.get_json()["status"] == "idea"


def test_pages_render(client):
    client.post("/use-cases/new", data=GOOD_FORM)
    for url in ("/use-cases", "/use-cases/new", "/use-cases/1", "/steering", "/inspections", "/inspections/new", "/healthz"):
        assert client.get(url).status_code == 200, url
