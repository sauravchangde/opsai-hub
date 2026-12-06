import json

import pytest

from app import create_app, db


class ScriptedLLM:
    """Returns queued answers in order, and records what it was asked."""

    name = "scripted"

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def complete(self, system, user):
        self.calls.append((system, user))
        a = self.answers.pop(0)
        return a if isinstance(a, str) else json.dumps(a)


@pytest.fixture
def app():
    app = create_app("app.config.TestConfig")
    yield app
    with app.app_context():
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


GOOD_FORM = {
    "title": "Inspection report to repair order", "problem": "Supervisors retype reports.",
    "business_unit": "Industry", "process": "Site inspection", "data_available": "reports",
    "owner": "Ops", "submitted_by": "tester",
    "time_cost_saving": "4", "safety_impact": "4", "sites_affected": "5",
    "data_readiness_gap": "2", "integration_difficulty": "3", "risk": "2",
}
