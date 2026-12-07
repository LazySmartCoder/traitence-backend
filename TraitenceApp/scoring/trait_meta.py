from __future__ import annotations

POSITIVE = "positive"
NEGATIVE = "negative"
NEUTRAL = "neutral"

# Dimensions where a higher score indicates more of a pattern that tends to carry
# costs in everyday life. Recommendations for these must focus on awareness,
# safeguards and repair rather than "developing" the trait.
NEGATIVE_DOMAINS: dict[str, set[str]] = {
    "PA": {"neuroticism"},
    "DPT": {
        "strategic_manipulation",
        "entitlement_and_admiration",
        "callousness_and_disregard",
    },
}

# Dimensions that describe a preference or a genuine two-pole continuum rather
# than a competency. Both ends are legitimate, so recommendations should be about
# intentional trade-offs instead of improvement.
NEUTRAL_DOMAINS: dict[str, set[str]] = {
    "PA": {"openness", "conscientiousness", "extraversion", "agreeableness"},
    "CLO": {
        "work_life_integration",
        "autonomy_orientation",
        "stability_orientation",
    },
    "AM": {"external_recognition_orientation"},
    "PSY": {"uncertainty_comfort"},
    "MR": {"flexible_goals"},
}

# Dimensions that read well as a left-to-right bipolar spectrum.
BIPOLAR_DOMAINS: dict[str, set[str]] = {
    "PA": {
        "openness",
        "conscientiousness",
        "extraversion",
        "agreeableness",
        "neuroticism",
    },
    "CLO": {
        "work_life_integration",
        "autonomy_orientation",
        "stability_orientation",
    },
    "AM": {"external_recognition_orientation"},
    "PSY": {"uncertainty_comfort"},
    "MR": {"flexible_goals"},
}


def orientation_for(module_code: str, domain: str) -> str:
    code = (module_code or "").strip().upper()
    key = (domain or "").strip()
    if key in NEGATIVE_DOMAINS.get(code, set()):
        return NEGATIVE
    if key in NEUTRAL_DOMAINS.get(code, set()):
        return NEUTRAL
    return POSITIVE


def is_bipolar(module_code: str, domain: str) -> bool:
    code = (module_code or "").strip().upper()
    return (domain or "").strip() in BIPOLAR_DOMAINS.get(code, set())
