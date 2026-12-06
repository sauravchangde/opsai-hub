"""Load sample use cases and run the sample inspection reports through the PoC.

All data here is made up for the demo. Run:  python -m scripts.seed
"""
from pathlib import Path

from app import create_app, db
from app.models import InspectionReport, UseCase
from app.poc.extract import ExtractionError
from app.poc.llm import LLMError
from app.poc.routes import create_draft
from app.portfolio import change_status, create_use_case

USE_CASES = [
    dict(title="Inspection report to repair order", business_unit="Industry",
         process="Site inspection", problem="Inspectors write long free-text reports; supervisors retype them into repair orders.",
         data_available="Several years of inspection reports and work orders", owner="Operations Excellence",
         time_cost_saving=4, safety_impact=4, sites_affected=5, data_readiness_gap=2, integration_difficulty=3, risk=2),
    dict(title="Insulation quantity take-off from drawings", business_unit="Industry",
         process="Tendering and quoting", problem="Estimators measure pipe lengths and fittings from isometric drawings by hand.",
         data_available="PDF isometrics; past quotes", owner="Estimating",
         time_cost_saving=5, safety_impact=1, sites_affected=4, data_readiness_gap=3, integration_difficulty=4, risk=3),
    dict(title="Scaffold request assistant", business_unit="Access Solutions",
         process="Scaffold planning", problem="Scaffold requests arrive incomplete and need several calls to clarify.",
         data_available="Request forms in email", owner="Access planning",
         time_cost_saving=3, safety_impact=3, sites_affected=4, data_readiness_gap=2, integration_difficulty=2, risk=2),
    dict(title="Safety observation trend summaries", business_unit="HSEQ",
         process="Safety reporting", problem="Hundreds of safety observations a month are read one by one; trends are spotted late.",
         data_available="Observation database", owner="HSEQ",
         time_cost_saving=3, safety_impact=5, sites_affected=5, data_readiness_gap=2, integration_difficulty=2, risk=3),
    dict(title="Marine refit schedule optimizer", business_unit="Marine & Offshore",
         process="Shipyard planning", problem="Crew plans for cabin refits are rebuilt by hand when the yard schedule shifts.",
         data_available="Yard schedules in spreadsheets", owner="Marine planning",
         time_cost_saving=4, safety_impact=1, sites_affected=2, data_readiness_gap=4, integration_difficulty=4, risk=3),
    dict(title="Meeting minutes chatbot", business_unit="Corporate",
         process="Internal meetings", problem="People want quick summaries of long meetings.",
         data_available="Teams recordings", owner="",
         time_cost_saving=2, safety_impact=1, sites_affected=2, data_readiness_gap=2, integration_difficulty=2, risk=2),
]


def seed_if_empty():
    """Load the sample data if the database has no use cases yet. Needs an app context."""
    if db.session.scalar(db.select(db.func.count(UseCase.id))):
        print("Database already has use cases; skipping seed.")
        return
    created = [create_use_case({**u, "submitted_by": "seed script"}) for u in USE_CASES]
    change_status(created[0], "proof_of_concept", actor="seed script", note="Picked at the first steering meeting")
    change_status(created[5], "on_hold", actor="seed script", note="Covered by MS Copilot already")
    samples = Path(__file__).resolve().parents[1] / "samples" / "inspection_reports"
    for p in sorted(samples.glob("*.txt")):
        try:
            create_draft(site="Sample site", asset=p.stem.split("_", 1)[1].replace("_", " "),
                         inspector="sample", report_text=p.read_text(encoding="utf-8"))
        except (ExtractionError, LLMError) as e:
            # A model hiccup must not stop the app from starting; the use cases are already saved.
            print(f"Skipped sample report {p.name}: {e}")
    print(f"Seeded {len(created)} use cases and "
          f"{db.session.scalar(db.select(db.func.count(InspectionReport.id)))} inspection drafts.")


def run():
    app = create_app()
    with app.app_context():
        seed_if_empty()


if __name__ == "__main__":
    run()
