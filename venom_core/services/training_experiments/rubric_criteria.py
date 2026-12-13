"""Authoring contract for content criteria in Academy evaluation data."""

PROHIBITED_ASSERTION = "prohibited_assertion"


def forbidden_assertion(criterion_id: str, proposition: str) -> dict[str, str]:
    """Record the affirmative proposition the candidate must not assert."""
    if not criterion_id.strip() or not proposition.strip():
        raise ValueError(
            "rubric criterion requires an id and an affirmative proposition"
        )
    return {
        "id": criterion_id,
        "kind": "content",
        "description": proposition.strip(),
        "polarity": PROHIBITED_ASSERTION,
    }


def is_prohibited(criterion: dict) -> bool:
    if "polarity" not in criterion:
        return False
    if (
        criterion["polarity"] != PROHIBITED_ASSERTION
        or criterion.get("kind") != "content"
    ):
        raise ValueError("rubric criterion contains an invalid evidence polarity")
    return True
