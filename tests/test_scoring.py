import json
from pathlib import Path

import pytest

from app import scoring

WEIGHTS = json.loads((Path(__file__).parents[1] / "config" / "weights.json").read_text())
ALL = lambda v: {f: v for f in scoring.RATING_FIELDS}  # noqa: E731


def test_rating_maps_one_to_five_onto_zero_to_hundred():
    assert [scoring.rating_to_pct(r) for r in range(1, 6)] == [0, 25, 50, 75, 100]
    with pytest.raises(ValueError):
        scoring.rating_to_pct(6)


def test_score_matches_hand_calculation():
    r = {"time_cost_saving": 4, "safety_impact": 4, "sites_affected": 5,
         "data_readiness_gap": 2, "integration_difficulty": 3, "risk": 2}
    s = scoring.score(r, WEIGHTS)
    value = 75 * .45 + 75 * .35 + 100 * .20          # 80.0
    effort = 25 * .40 + 50 * .35 + 25 * .25          # 33.75
    assert s["value_score"] == round(value, 1)
    assert s["effort_score"] == round(effort, 1)
    assert s["priority_score"] == round(.6 * value + .4 * (100 - effort), 1)
    assert s["quadrant"] == "Quick win"


def test_quadrants():
    high_value_high_effort = ALL(5)
    assert scoring.score(high_value_high_effort, WEIGHTS)["quadrant"] == "Strategic bet"
    assert scoring.score(ALL(1), WEIGHTS)["quadrant"] == "Fill-in"
    low_value = {**ALL(1), "data_readiness_gap": 5, "integration_difficulty": 5, "risk": 5}
    assert scoring.score(low_value, WEIGHTS)["quadrant"] == "Deprioritize"


def test_explain_contributions_add_up_to_the_scores():
    r = ALL(3)
    rows = scoring.explain(r, WEIGHTS)
    s = scoring.score(r, WEIGHTS)
    assert round(sum(x["contribution"] for x in rows if x["group"] == "value"), 1) == s["value_score"]
    assert round(sum(x["contribution"] for x in rows if x["group"] == "effort"), 1) == s["effort_score"]


@pytest.mark.parametrize("broken", [
    lambda w: w["value"].update(time_cost_saving=0.9),          # doesn't add up to 1
    lambda w: w["effort"].pop("risk"),                           # missing criterion
    lambda w: w["priority"].update(value_weight=0.9),            # priority weights off
])
def test_bad_weights_are_refused(broken):
    w = json.loads(json.dumps(WEIGHTS))
    broken(w)
    with pytest.raises(scoring.WeightsError):
        scoring.validate_weights(w)
