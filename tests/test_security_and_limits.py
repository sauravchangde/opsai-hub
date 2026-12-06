import pytest

from app import create_app, db
from app.config import TestConfig
from app.models import InspectionReport, UseCase
from app.poc.extract import extract
from app.poc.llm import AzureLLM, LLMError, v1_base_url
from app.poc.usage import calls_today
from tests.conftest import ScriptedLLM
from tests.test_extract import GOOD, REPORT


class PasswordConfig(TestConfig):
    DEMO_PASSWORD = "open-sesame"
    SECRET_KEY = "x" * 32


def test_password_gate_protects_pages_and_api():
    c = create_app(PasswordConfig).test_client()
    r = c.get("/use-cases")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert c.get("/api/use-cases").status_code == 401
    assert c.post("/api/inspections", json={"report_text": REPORT}).status_code == 401
    assert c.get("/healthz").status_code == 200          # platform health check stays open
    assert c.post("/login", data={"password": "nope"}).status_code == 401
    assert c.get("/use-cases").status_code == 302         # still locked
    r = c.post("/login?next=/steering", data={"password": "open-sesame"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/steering")
    assert c.get("/use-cases").status_code == 200
    assert c.get("/api/use-cases").status_code == 200
    c.get("/logout")
    assert c.get("/use-cases").status_code == 302


def test_login_never_redirects_to_another_site():
    c = create_app(PasswordConfig).test_client()
    for bad in ("https://evil.example", "//evil.example"):
        r = c.post(f"/login?next={bad}", data={"password": "open-sesame"})
        assert "evil" not in r.headers["Location"]


def test_password_without_a_real_secret_key_refuses_to_start():
    class Weak(TestConfig):
        DEMO_PASSWORD = "pw"
        SECRET_KEY = "change-me"

    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(Weak)


def test_daily_cap_counts_every_call_including_retries():
    class Capped(TestConfig):
        LLM_DAILY_CALL_LIMIT = 3

    app = create_app(Capped, llm=ScriptedLLM(GOOD, "not json", GOOD, GOOD))
    c = app.test_client()
    assert c.post("/inspections/new", data={"site": "S", "asset": "A", "report_text": REPORT}).status_code == 302
    assert c.post("/inspections/new", data={"site": "S", "asset": "A", "report_text": REPORT}).status_code == 302
    r = c.post("/inspections/new", data={"site": "S", "asset": "A", "report_text": REPORT})
    assert r.status_code == 400 and b"daily limit of 3 model calls" in r.data
    with app.app_context():
        assert calls_today() == 3                              # 1 + (1 retry = 2); the third request got no slot
        assert db.session.scalar(db.select(db.func.count(InspectionReport.id))) == 2
    assert b"Model calls today: <b>3 of 3</b>" in c.get("/inspections/new").data


def test_offline_stand_in_is_not_capped():
    class Tiny(TestConfig):
        LLM_DAILY_CALL_LIMIT = 1

    c = create_app(Tiny).test_client()
    for _ in range(3):
        assert c.post("/api/inspections", json={"site": "S", "asset": "A", "report_text": REPORT}).status_code == 201


def test_azure_drops_temperature_when_the_model_rejects_it():
    from types import SimpleNamespace

    calls = []

    def create(**kw):
        calls.append(kw)
        if "temperature" in kw:
            raise Exception("Unsupported value: 'temperature' does not support 0 with this model.")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"findings": [], "summary": "ok"}'))])

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    llm = AzureLLM(endpoint=None, api_key=None, deployment="gpt-5-mini", client=fake)
    extract(llm, REPORT)
    extract(llm, REPORT)
    assert ["temperature" in c for c in calls] == [True, False, False]   # one retry, then never sent again


def test_azure_other_errors_are_not_retried():
    from types import SimpleNamespace

    def create(**kw):
        raise Exception("401 Access denied due to invalid subscription key")

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    with pytest.raises(LLMError, match="invalid subscription key"):
        AzureLLM(endpoint=None, api_key=None, deployment="d", client=fake).complete("s", "u")


@pytest.mark.parametrize("endpoint", [
    "https://res.openai.azure.com", "https://res.openai.azure.com/",
    "https://res.openai.azure.com/openai", "https://res.openai.azure.com/openai/v1/",
])
def test_v1_base_url(endpoint):
    assert v1_base_url(endpoint) == "https://res.openai.azure.com/openai/v1/"


def test_seed_on_start_survives_model_failures():
    class Seeding(TestConfig):
        SEED_DEMO_DATA = True

    app = create_app(Seeding, llm=ScriptedLLM(*["{"] * 10))   # every model answer is broken
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(UseCase.id))) == 6
        assert db.session.scalar(db.select(db.func.count(InspectionReport.id))) == 0
