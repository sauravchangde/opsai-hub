from pathlib import Path
from types import SimpleNamespace

import pytest

from app.poc.extract import ExtractionError, extract
from app.poc.llm import AzureLLM, OfflineLLM
from app.poc.schema import REPAIR_CATALOG, DamageType
from tests.conftest import ScriptedLLM

SAMPLES = Path(__file__).parents[1] / "samples" / "inspection_reports"
REPORT = "Cladding dented near the flange. Insulation is soaked at the low point."
GOOD = {"findings": [
    {"component": "pipe", "location": "near the flange", "damage_type": "damaged_cladding", "severity": "medium",
     "evidence": "Cladding dented near the flange."},
    {"component": "pipe", "location": "low point", "damage_type": "wet_insulation", "severity": "high",
     "evidence": "Insulation is soaked at the low point."}], "summary": "Two issues."}


def test_valid_output_becomes_a_draft_with_catalog_actions():
    draft, warnings = extract(ScriptedLLM(GOOD), REPORT, site="Refinery", asset="Line 6")
    assert warnings == [] and draft["attempts"] == 1
    order = draft["repair_order"]
    assert order["priority"] == "P1"  # worst severity is high
    assert [a["action"] for a in order["actions"]] == [
        REPAIR_CATALOG[DamageType.damaged_cladding], REPAIR_CATALOG[DamageType.wet_insulation]]


def test_malformed_output_is_retried_once_with_the_error():
    llm = ScriptedLLM("this is not json", GOOD)
    draft, _ = extract(llm, REPORT)
    assert draft["attempts"] == 2
    assert "not valid for the schema" in llm.calls[1][1]


def test_two_bad_answers_raise_instead_of_guessing():
    bad_enum = {"findings": [{**GOOD["findings"][0], "damage_type": "exploded"}], "summary": "x"}
    with pytest.raises(ExtractionError, match="invalid output twice"):
        extract(ScriptedLLM("{", bad_enum), REPORT)


def test_evidence_not_in_the_report_is_flagged():
    invented = {"findings": [{**GOOD["findings"][0], "evidence": "Valve body cracked."}], "summary": "x"}
    draft, warnings = extract(ScriptedLLM(invented), REPORT)
    assert draft["findings"][0]["grounded"] is False
    assert "does not appear in the report" in warnings[0]


def test_empty_and_oversized_reports_are_refused():
    with pytest.raises(ExtractionError):
        extract(ScriptedLLM(GOOD), "   ")
    with pytest.raises(ExtractionError):
        extract(ScriptedLLM(GOOD), "x" * 9000)


def test_offline_stand_in_on_samples():
    text = (SAMPLES / "01_refinery_steam_line.txt").read_text()
    draft, warnings = extract(OfflineLLM(), text)
    types = [f["damage_type"] for f in draft["findings"]]
    assert types == ["damaged_cladding", "wet_insulation", "corrosion_under_insulation", "sealing_failure"]
    assert all(f["grounded"] for f in draft["findings"]) and warnings == []
    none_draft, none_warn = extract(OfflineLLM(), (SAMPLES / "05_no_findings.txt").read_text())
    assert none_draft["findings"] == [] and "No damage was found" in none_warn[0]


def test_azure_client_is_called_in_json_mode():
    sent = {}

    def create(**kw):
        sent.update(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"findings": [], "summary": "ok"}'))])

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    llm = AzureLLM(endpoint=None, api_key=None, deployment="gpt-4o-mini", client=fake)
    draft, _ = extract(llm, REPORT)
    assert sent["model"] == "gpt-4o-mini"
    assert sent["response_format"] == {"type": "json_object"} and sent["temperature"] == 0
    assert sent["messages"][0]["role"] == "system" and "REPORT:" in sent["messages"][1]["content"]
