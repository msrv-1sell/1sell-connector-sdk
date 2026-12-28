from importlib.metadata import entry_points
from pathlib import Path
import json
import sqlite3

import pytest


PAYMENT = "20000000-0000-4000-8000-000000000001"
SALE = "20000000-0000-4000-8000-000000000002"
SETTLEMENT = "20000000-0000-4000-8000-000000000003"
REFUND = "20000000-0000-4000-8000-000000000004"
REFUND_DOC = "20000000-0000-4000-8000-000000000005"
EMAIL = "fixture-buyer@example.test"

CONTEXT = {"tenant_id": "synthetic-store", "profile_id": "profile-a", "profile_version": "v1",
           "country": "DE", "currency": "EUR", "settings": {"fiscal-mode": "prepayment_and_settlement"}}


def snapshot(document, purpose, value):
    return {"document_id": document, "purpose": purpose, "email": EMAIL,
            "lines": [{"kind": "item", "description": "Fixture item", "quantity": "1", "unit_amount": value}]}


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setenv("ONESELL_FISCAL_FIXTURE_DB", str(tmp_path / "authority.sqlite3"))
    point, = entry_points(group="onesell.checkout.payment.v1", name="fixture-fiscal")
    assert point.dist.version == "1.0.1"
    return point.load()


def test_neutral_payment_refund_settlement_and_lookup_across_instances(factory, tmp_path):
    adapter = factory()
    assert "payment.fiscal-delivery-observation" in adapter.manifest()["capabilities"]
    assert adapter.fiscal_policy(CONTEXT["settings"]) == {"mode":"prepayment_and_settlement"}
    base = {"order_id":"order-a", "money":{"currency":"EUR","minor_units":1230}}
    payment = {**base, "operation_id":PAYMENT, "method_id":"test"}
    result = adapter.start_payment(CONTEXT, {**payment, "fiscal":snapshot(SALE,"prepayment","12.30")})
    assert result["fiscal_document"] == {"document_id":SALE,"registration_status":"registered","delivery_status":"unknown"}
    observed = factory().lookup_payment(CONTEXT, {**payment, "fiscal_document_id":SALE, "external_id":result["external_id"]})
    assert observed["fiscal_document"]["delivery_status"] == "delivered"
    source = {"payment_operation_id":PAYMENT,"payment_external_id":result["external_id"]}
    settlement = {**base, **source, "operation_id":SETTLEMENT, "fiscal_document_id":SETTLEMENT, "payment_money":base["money"]}
    issue = {**settlement, "fiscal":snapshot(SETTLEMENT,"settlement","12.30")}
    receipt = factory().issue_fiscal_document(CONTEXT, issue)
    assert receipt == factory().issue_fiscal_document(CONTEXT, issue)
    lookup = {**settlement, "fiscal_external_id":receipt["fiscal_external_id"]}
    assert factory().lookup_fiscal_document(CONTEXT, lookup)["delivery_status"] == "delivered"
    assert factory().lookup_fiscal_document(CONTEXT, {**lookup, "order_id":"foreign"})["registration_status"] == "unknown"
    with pytest.raises(ValueError, match="fixture_idempotency_conflict"):
        factory().issue_fiscal_document(CONTEXT, {**issue, "order_id":"foreign"})
    refund = {**base, **source, "operation_id":REFUND, "money":{"currency":"EUR","minor_units":100}}
    refunded = factory().start_refund(CONTEXT, {**refund, "fiscal":snapshot(REFUND_DOC,"refund","1.00")})
    assert refunded["status"] == "succeeded"
    with sqlite3.connect(tmp_path / "authority.sqlite3") as database:
        rows = list(database.execute("SELECT * FROM effects"))
    assert len(rows) == 3 and EMAIL not in json.dumps(rows)


def test_fixture_scope_keeps_other_profile_and_shop_unaware(factory):
    baseline = {"order_id":"order-a","operation_id":PAYMENT,"money":{"currency":"EUR","minor_units":1230}}
    result = factory().start_payment(CONTEXT, {**baseline, "fiscal":snapshot(SALE,"prepayment","12.30")})
    for change in ({"tenant_id":"other-store"},{"profile_id":"other-profile"},{"profile_version":"v2"}):
        lookup = {**baseline, "fiscal_document_id":SALE, "external_id":result["external_id"]}
        answer = factory().lookup_payment({**CONTEXT, **change}, lookup)
        assert answer["status"] == "unknown" and answer["fiscal_document"]["delivery_status"] == "unknown"
