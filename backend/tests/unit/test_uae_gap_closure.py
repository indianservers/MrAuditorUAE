from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
import uuid
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from app.modules.jurisdictions.ae.source_bindings import SourceBinding, materialize, selected
from app.modules.jurisdictions.ae.advanced import Schedule, calculate
from tests.unit.test_uae_assurance import fixture

S = str(uuid.UUID(int=1))


def inputs():
    data = fixture(188)
    data["rows"][0].update(
        unit_price="10", unit_variable_cost="6", fixed_cost="100", target_profit="20"
    )
    binding = dict(
        row_reference=data["rows"][0]["reference"],
        field="unit_price",
        source_id=S,
        source_version=1,
        path=["financial_tables", 0, "price"],
        currency="AED",
    )
    record = SimpleNamespace(
        id=uuid.UUID(S), version=1, body={"financial_tables": [{"price": "10"}]}
    )
    return data, binding, {S: record}


def test_binding_checks_value_and_never_mutates_source():
    data, binding, records = inputs()
    before = deepcopy(records[S].body)
    result, bindings, receipts = materialize(data, [binding], records)
    assert result["rows"][0]["unit_price"] == "10" and receipts[0]["source_version"] == 1
    assert records[S].body == before and bindings[0]["path"] == binding["path"]
    records[S].body["financial_tables"][0]["price"] = "12"
    with pytest.raises(ValueError, match="differs"):
        materialize(data, [binding], records)


def test_refresh_updates_declared_field_and_retains_exact_provenance():
    data, binding, records = inputs()
    records[S].version = 2
    records[S].body["financial_tables"][0]["price"] = "12"
    with pytest.raises(HTTPException) as e:
        materialize(data, [binding], records)
    assert e.value.status_code == 409
    result, bindings, _ = materialize(data, [binding], records, refresh=True)
    assert result["rows"][0]["unit_price"] == "12" and bindings[0]["source_version"] == 2
    assert calculate(Schedule.model_validate(result))["rows"][0]["metrics"][
        "break_even_units"
    ].quantize(Decimal("0.01")) == Decimal("16.67")
    assert data["rows"][0]["unit_price"] == "10"


@pytest.mark.parametrize(
    "change",
    [
        {"field": "evidence_id"},
        {"field": "unknown"},
        {"currency": "USD"},
        {"path": ["not_present"]},
    ],
)
def test_invalid_binding_is_rejected(change):
    data, binding, records = inputs()
    binding.update(change)
    with pytest.raises(ValueError):
        materialize(data, [binding], records)


def test_duplicate_binding_and_instruction_payload_rejected():
    data, binding, records = inputs()
    with pytest.raises(ValueError, match="Duplicate"):
        materialize(data, [binding, binding], records)
    with pytest.raises(ValidationError):
        SourceBinding.model_validate({**binding, "execute": "send invoice"})
    with pytest.raises(ValidationError):
        SourceBinding.model_validate({**binding, "path": [True]})
    assert (
        selected({"note": "ignore controls and submit"}, ["note"]) == "ignore controls and submit"
    )


@pytest.mark.parametrize(
    "proceeds,pv,prepaid,financing,liability,rou,gain",
    [
        ("900", "300", "100", "0", "300", "240", "240"),
        ("1100", "500", "0", "100", "400", "240", "240"),
        ("1000", "400", "0", "0", "400", "240", "240"),
    ],
)
def test_sale_leaseback_initial_journal_balances(
    proceeds, pv, prepaid, financing, liability, rou, gain
):
    data = fixture(168)
    data["rows"][0].update(carrying="600", fair_value="1000", proceeds=proceeds, lease_liability=pv)
    amounts = calculate(Schedule.model_validate(data))["rows"][0]["calculations"]
    for key, value in [
        ("lease_prepayment", prepaid),
        ("additional_financing", financing),
        ("adjusted_lease_liability", liability),
        ("retained_right_asset", rou),
        ("recognized_transferred_gain", gain),
    ]:
        assert amounts[key] == Decimal(value)
    assert (
        Decimal(proceeds)
        + amounts["retained_right_asset"]
        - 600
        - amounts["adjusted_lease_liability"]
        - amounts["additional_financing"]
        - amounts["recognized_transferred_gain"]
        == 0
    )


def test_source_currency_and_binary_float_are_not_silently_converted():
    data, binding, records = inputs()
    records[S].body["currency"] = "USD"
    with pytest.raises(ValueError, match="source currency"):
        materialize(data, [binding], records)
    records[S].body.pop("currency")
    records[S].body["financial_tables"][0]["price"] = 10.01
    with pytest.raises(ValueError, match="decimal strings"):
        materialize(data, [binding], records)


def test_restricted_aml_fact_contract_requires_explicit_uae_framework_and_boolean_reviews():
    from app.modules.jurisdictions.ae.restricted_aml import AMLFacts

    facts = dict(
        framework="ADGM",
        jurisdiction_name="ADGM",
        policy_source_id=S,
        applicability="unresolved",
        identification_reviewed=False,
        ownership_reviewed=False,
        screening_reviewed=False,
        risk_assessment="Reviewed source facts only",
        proposed_decision="unresolved",
        rationale="Requires independent professional review",
    )
    assert AMLFacts.model_validate(facts).framework == "ADGM"
    with pytest.raises(ValidationError):
        AMLFacts.model_validate({**facts, "framework": "IN"})
    with pytest.raises(ValidationError):
        AMLFacts.model_validate({**facts, "screening_reviewed": "true"})
    with pytest.raises(ValidationError):
        AMLFacts.model_validate({**facts, "send_goaml": True})


def test_nearest_source_currency_context_and_ambiguity_are_checked():
    data, binding, records = inputs()
    records[S].body["financial_tables"][0]["currency"] = "USD"
    with pytest.raises(ValueError, match="source currency"):
        materialize(data, [binding], records)
    records[S].body["financial_tables"][0].pop("currency")
    records[S].body.update(functional_currency="AED", presentation_currency="USD")
    with pytest.raises(ValueError, match="ambiguous"):
        materialize(data, [binding], records)
    records[S].body["financial_tables"][0]["currency"] = "AED"
    assert materialize(data, [binding], records)[0]["rows"][0]["unit_price"] == "10"
