"""What the model must return, and the repair catalog the app applies to it.

The model only *extracts* findings from the inspector's text. The repair
actions come from a fixed catalog keyed by damage type, so the drafted repair
order uses the company's own standard wording, not whatever the model invents.
The catalog below is sample wording for this demo; a real deployment would load
the company's own work-instruction texts.
"""
from enum import Enum

from pydantic import BaseModel, Field


class DamageType(str, Enum):
    damaged_cladding = "damaged_cladding"
    wet_insulation = "wet_insulation"
    corrosion_under_insulation = "corrosion_under_insulation"
    missing_insulation = "missing_insulation"
    sealing_failure = "sealing_failure"
    heat_loss = "heat_loss"
    other = "other"


class Severity(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"


class Finding(BaseModel):
    component: str = Field(min_length=1, max_length=120, description="e.g. pipe, vessel, valve, flange")
    location: str = Field(min_length=1, max_length=200, description="where on the asset, as the inspector said it")
    damage_type: DamageType
    severity: Severity
    evidence: str = Field(min_length=3, description="the exact words from the report this finding is based on")


class Extraction(BaseModel):
    findings: list[Finding]
    summary: str = Field(max_length=600)


REPAIR_CATALOG = {
    DamageType.damaged_cladding: "Remove and replace the damaged cladding section; reseal the joints.",
    DamageType.wet_insulation: "Strip the wet insulation, let the surface dry, reinsulate and reclad.",
    DamageType.corrosion_under_insulation: (
        "Strip insulation and expose the surface; refer to the integrity engineer before "
        "surface protection and reinsulation."
    ),
    DamageType.missing_insulation: "Install insulation and cladding to the original specification.",
    DamageType.sealing_failure: "Reseal cladding joints and penetrations.",
    DamageType.heat_loss: "Investigate the heat loss: check insulation thickness, gaps and joints.",
    DamageType.other: "Supervisor to define the action.",
}

SEVERITY_RANK = {Severity.low: 1, Severity.medium: 2, Severity.high: 3}
PRIORITY_BY_SEVERITY = {Severity.high: "P1", Severity.medium: "P2", Severity.low: "P3"}
