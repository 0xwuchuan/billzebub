from decimal import Decimal

from billzebub.jev import (
    DEFAULT_MIN_CONFIDENCE,
    DEFAULT_MODEL,
    JEV_INSTRUCTIONS,
    JevClientConfig,
    JevDerivedState,
    JevSubject,
    SimilarConfirmed,
    jev_questions,
    jev_state,
)

FAKE_KEY = "synthetic-typesafe-key"


def test_default_model_is_jev_1_16_and_env_overrides_it() -> None:
    assert DEFAULT_MODEL == "jev-1.16.0"
    base = {"TYPESAFE_API_KEY": FAKE_KEY}
    default = JevClientConfig.from_environment(base)
    override = JevClientConfig.from_environment({**base, "BILLZEBUB_JEV_MODEL": "jev-1.17.0"})
    assert default is not None
    assert default.model == "jev-1.16.0"
    assert override is not None
    assert override.model == "jev-1.17.0"
    assert DEFAULT_MIN_CONFIDENCE == Decimal("0.5")


def test_instructions_prefer_owner_history_and_descriptions() -> None:
    assert "owner_confirmed" in JEV_INSTRUCTIONS
    assert "jev_applied" in JEV_INSTRUCTIONS
    assert "description" in JEV_INSTRUCTIONS
    questions = jev_questions(())
    assert questions["category"].instructions == JEV_INSTRUCTIONS


def test_state_includes_example_dates_labels_and_derived_labels() -> None:
    subject = JevSubject(
        counterparty="Synthetic Cafe",
        amount="-4.00",
        currency="SGD",
        effective_date="2026-03-07",
        kind="expense",
        similar_confirmed_transactions=(
            SimilarConfirmed(
                counterparty="Synthetic Cafe",
                normalized_counterparty="synthetic cafe",
                amount="-4.50",
                currency="SGD",
                kind="expense",
                category="Dining",
                date="2026-03-01",
                source="owner_confirmed",
            ),
        ),
        derived=JevDerivedState(source_channel="statement", local_weekday="saturday"),
    )
    state = jev_state(subject)
    assert state["source_channel"] == "statement"
    assert state["local_weekday"] == "saturday"
    assert "institution" not in state
    assert state["similar_confirmed_transactions"][0]["date"] == "2026-03-01"
    assert state["similar_confirmed_transactions"][0]["source"] == "owner_confirmed"
