"""Use-case scoring.

A deliberately simple weighted formula that a steering committee can read and
change (weights live in config/weights.json), rather than a black-box model.

    value    = weighted average of time/cost saving, safety impact, sites affected
    effort   = weighted average of data-readiness gap, integration difficulty, risk
    priority = value_weight * value + ease_weight * (100 - effort)

Ratings are 1-5 and are mapped to 0-100 so every score reads the same way.
"""
import json

VALUE_FIELDS = ("time_cost_saving", "safety_impact", "sites_affected")
EFFORT_FIELDS = ("data_readiness_gap", "integration_difficulty", "risk")
RATING_FIELDS = VALUE_FIELDS + EFFORT_FIELDS

QUADRANTS = {
    (True, False): "Quick win",       # high value, low effort
    (True, True): "Strategic bet",    # high value, high effort
    (False, False): "Fill-in",        # low value, low effort
    (False, True): "Deprioritize",    # low value, high effort
}


class WeightsError(ValueError):
    pass


def load_weights(path):
    with open(path, encoding="utf-8") as f:
        weights = json.load(f)
    validate_weights(weights)
    return weights


def validate_weights(weights):
    for group, fields in (("value", VALUE_FIELDS), ("effort", EFFORT_FIELDS)):
        part = weights.get(group, {})
        if set(part) != set(fields):
            raise WeightsError(f"'{group}' weights must cover exactly {fields}")
        if any(w < 0 for w in part.values()):
            raise WeightsError(f"'{group}' weights must not be negative")
        if abs(sum(part.values()) - 1.0) > 1e-6:
            raise WeightsError(f"'{group}' weights must add up to 1.0")
    pr = weights.get("priority", {})
    if abs(pr.get("value_weight", 0) + pr.get("ease_weight", 0) - 1.0) > 1e-6:
        raise WeightsError("priority value_weight + ease_weight must add up to 1.0")


def rating_to_pct(rating):
    """Map a 1-5 rating to 0-100."""
    if not isinstance(rating, int) or not 1 <= rating <= 5:
        raise ValueError(f"rating must be an integer from 1 to 5, got {rating!r}")
    return (rating - 1) * 25.0


def score(ratings, weights):
    """Return value, effort, priority (0-100, one decimal) and a quadrant label."""
    value = sum(rating_to_pct(ratings[f]) * weights["value"][f] for f in VALUE_FIELDS)
    effort = sum(rating_to_pct(ratings[f]) * weights["effort"][f] for f in EFFORT_FIELDS)
    pr = weights["priority"]
    priority = pr["value_weight"] * value + pr["ease_weight"] * (100 - effort)
    threshold = weights.get("quadrant_threshold", 50)
    quadrant = QUADRANTS[(value >= threshold, effort >= threshold)]
    return {
        "value_score": round(value, 1),
        "effort_score": round(effort, 1),
        "priority_score": round(priority, 1),
        "quadrant": quadrant,
    }


def explain(ratings, weights):
    """Per-criterion contribution, for the 'why is this ranked here?' panel."""
    rows = []
    for group, fields in (("value", VALUE_FIELDS), ("effort", EFFORT_FIELDS)):
        for f in fields:
            pct = rating_to_pct(ratings[f])
            w = weights[group][f]
            rows.append(
                {"group": group, "criterion": f, "rating": ratings[f], "weight": w,
                 "contribution": round(pct * w, 1)}
            )
    return rows
