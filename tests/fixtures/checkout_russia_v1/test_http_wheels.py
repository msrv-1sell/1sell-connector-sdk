"""Integration across both installed adapter entry points and independent provider storage."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from importlib.metadata import entry_points
from pathlib import Path
import socket
import subprocess
import sys
import time
from uuid import uuid4

import pytest

from server import BANK_PORT, DELIVERY_PORT, Store, read, write


def installed(kind, name):
    (point,) = entry_points(group=f"onesell.checkout.{kind}.v1", name=name)
    assert point.dist.version == "0.1.1"
    return point.load()()


@contextmanager
def authority(provider, path):
    port = BANK_PORT if provider == "bank" else DELIVERY_PORT
    with subprocess.Popen([sys.executable, "-I", str(Path(__file__).with_name("server.py")), provider, "--db", str(path)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as process:
        try:
            for _ in range(50):
                if process.poll() is not None:
                    raise RuntimeError("fixture server failed to start")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.02)
            else:
                raise RuntimeError("fixture server did not start")
            yield Store(path)
        finally:
            process.terminate()
            process.wait(timeout=5)


def context(kind, shop="a"):
    return {
        "tenant_id": f"shop-{shop}", "profile_id": f"{kind}-{shop}", "profile_version": "1",
        "country": "RU", "currency": "RUB",
        "settings": ({"terminal-key": f"store-{shop}DEMO", "taxation": "usn_income", "item-vat": "vat10",
                      "delivery-vat": "none"} if kind == "payment" else
                     {"source-station": f"fixture-source-{shop}", "origin-locality": "Москва", "volumetric-divisor": 5000}),
        "secrets": ({"password": "synthetic-password"} if kind == "payment" else {"api-token": f"fixture-bearer-{shop}"}),
    }


def money(value):
    return {"currency": "RUB", "minor_units": value}


def row(title, value, quantity=1, kind="item"):
    return {"description": title, "quantity": str(quantity), "unit_amount": value, "kind": kind}


def fiscal(purpose, lines):
    return {"document_id": str(uuid4()), "purpose": purpose, "email": "buyer@example.test", "lines": lines}


ORDER = [row("Товар А", "400.00", 2), row("Товар Б", "450.50"), row("Доставка", "345.50", kind="delivery")]


def payment_request(method_id="card"):
    return {"operation_id": str(uuid4()), "order_id": "order-synthetic", "method_id": method_id,
            "return_url": "https://shop.example.test/payment", "money": money(159600), "fiscal": fiscal("sale", ORDER)}


def lookup_only(request, **changes):
    return {**{k: v for k, v in request.items() if k != "fiscal"},
            "fiscal_document_id": request["fiscal"]["document_id"], **changes}


def change_payment(store, profile, external, status):
    tenant = profile["settings"]["terminal-key"]

    def transaction(db):
        record = read(db, tenant, "payment", external)
        assert record is not None
        record["Status"] = status
        write(db, tenant, "payment", external, record)

    store.update(transaction)


def refund_request(payment, external, value, lines):
    return {"operation_id": str(uuid4()), "order_id": payment["order_id"],
            "payment_operation_id": payment["operation_id"], "payment_external_id": external,
            "payment_amount": "1596.00", "money": money(value), "fiscal": fiscal("refund", lines)}


def test_card_exact_amounts_and_loss_after_refund_commit(monkeypatch, tmp_path):
    monkeypatch.setenv("ONESELL_TBANK_REHEARSAL", "1")
    path = tmp_path / "payment.sqlite"
    profile = context("payment")
    payment = payment_request()
    bank = installed("payment", "tbank")
    with authority("bank", path) as store:
        started = bank.start_payment(profile, payment)
        assert started["redirect_url"].startswith("https://securepay.tinkoff.ru/pay/")
        assert started["status"] == "pending" and started["fiscal_document"]["delivery_status"] == "unknown"
        external = started["external_id"]
        pinned = lookup_only(payment, external_id=external)
        assert bank.lookup_payment(profile, pinned)["status"] == "pending"
        assert store.count("bank:Init") == 1
        change_payment(store, profile, external, "AUTH_FAIL")
        assert bank.lookup_payment(profile, pinned)["status"] == "pending"
        change_payment(store, profile, external, "CONFIRMED")
        assert bank.lookup_payment(profile, pinned)["status"] == "succeeded"
        assert bank.lookup_payment(context("payment", "b"), pinned)["status"] == "unknown"
        for value, lines in [(40000, [row("Товар А", "400.00")]), (45050, [row("Товар Б", "450.50")])]:
            result = bank.start_refund(profile, refund_request(payment, external, value, lines))
            assert result["status"] == "succeeded" and result["money"] == money(value)
            assert result["fiscal_document"]["registration_status"] == "unknown"
        last = refund_request(payment, external, 74550, [row("Товар А", "400.00"), row("Доставка", "345.50", kind="delivery")])
        store.switch("drop:Cancel", 1)
        assert bank.start_refund(profile, last)["status"] == "unknown"
        assert store.count("bank:refund-committed") == 3
    with authority("bank", path) as store:
        restarted = installed("payment", "tbank")
        pending = restarted.lookup_refund(profile, lookup_only(last))
        assert pending["status"] == "unknown"
        assert store.count("bank:Cancel") == 3 and store.count("bank:refund-committed") == 3
        assert restarted.lookup_payment(profile, pinned)["status"] == "unknown"
        terminal = profile["settings"]["terminal-key"]
        record = store.update(lambda db: read(db, terminal, "payment", external))
        assert record["Amount"] == 0 and record["Status"] == "REFUNDED"


def test_recover_card_and_sbp_without_new_links(monkeypatch, tmp_path):
    monkeypatch.setenv("ONESELL_TBANK_REHEARSAL", "1")
    profile = context("payment", "b")
    bank = installed("payment", "tbank")
    path = tmp_path / "recover.sqlite"
    card, sbp = payment_request(), payment_request("sbp")
    with authority("bank", path) as store:
        store.switch("drop:Init", 1)
        assert bank.start_payment(profile, card)["status"] == "unknown"
    with authority("bank", path) as store:
        bank = installed("payment", "tbank")
        recovered = bank.lookup_payment(profile, lookup_only(card))
        assert recovered["status"] == "pending" and "redirect_url" not in recovered
        assert store.count("bank:Init") == 1
        card_id = recovered["external_id"]
        change_payment(store, profile, card_id, "AUTH_FAIL")
        assert bank.lookup_payment(profile, lookup_only(card, external_id=card_id))["status"] == "pending"
        change_payment(store, profile, card_id, "REJECTED")
        assert bank.lookup_payment(profile, lookup_only(card, external_id=card_id))["status"] == "failed"
        qr = bank.start_payment(profile, sbp)
        assert qr["redirect_url"] == "https://qr.nspk.ru/synthetic" and store.count("bank:GetQr") == 1
        qr_id = qr["external_id"]
        change_payment(store, profile, qr_id, "AUTHORIZING")
        assert bank.lookup_payment(profile, lookup_only(sbp, external_id=qr_id))["status"] == "pending"
        change_payment(store, profile, qr_id, "REJECTED")
        assert bank.lookup_payment(profile, lookup_only(sbp, external_id=qr_id))["status"] == "failed"
        lost = payment_request("sbp")
        store.switch("drop:GetQr", 1)
        assert bank.start_payment(profile, lost)["status"] == "unknown"
        outcome = bank.lookup_payment(profile, lookup_only(lost))
        assert outcome["status"] == "pending" and "redirect_url" not in outcome
        assert store.count("bank:GetQr") == 2


def test_full_refund_then_fresh_purchase_lookup_stays_unknown(monkeypatch, tmp_path):
    monkeypatch.setenv("ONESELL_TBANK_REHEARSAL", "1")
    profile = context("payment", "b")
    bank = installed("payment", "tbank")
    payment = payment_request("sbp")
    with authority("bank", tmp_path / "full.sqlite") as store:
        started = bank.start_payment(profile, payment)
        external = started["external_id"]
        change_payment(store, profile, external, "CONFIRMED")
        assert bank.lookup_payment(profile, lookup_only(payment, external_id=external))["status"] == "succeeded"
        result = bank.start_refund(profile, refund_request(payment, external, 159600, ORDER))
        assert result["status"] == "succeeded" and store.count("bank:refund-committed") == 1
        assert bank.lookup_payment(profile, lookup_only(payment))["status"] == "unknown"


def shipping_request(method="door"):
    address = "Примерная 1" if method == "door" else None
    return {"method_id": method, "currency": "RUB", "dispatch": {
        "origin": {"locality": "Москва"}, "destination": {"locality": "Москва", "address": address},
        "parcels": [
            {"parcel_id": "parcel-1", "gross_g": 1300, "outer_mm": {"length": 300, "width": 200, "height": 170},
             "contents": [{"line_id": "sku-a", "quantity": 1}, {"line_id": "sku-b", "quantity": 1}]},
            {"parcel_id": "parcel-2", "gross_g": 650, "outer_mm": {"length": 200, "width": 160, "height": 100},
             "contents": [{"line_id": "sku-a", "quantity": 1}]},
        ]}}


def shipment(base, quote, *ids):
    identity = str(uuid4())
    return {"operation_id": identity, "sender_ref": identity, "order_id": "order-synthetic",
            "method_id": base["method_id"], "dispatch": base["dispatch"], "quote_ref": quote["quote_ref"],
            "parcel_ids": list(ids), "pickup_point_id": quote["points"][0]["id"] if quote["points"] else None,
            "recipient": {"name": "Покупатель " + "А" * 140, "phone": "+12025550131",
                          "address": base["dispatch"]["destination"]["address"]},
            "items": {"sku-a": {"title": "Товар А", "unit_price": "400.00", "weight_g": 500},
                      "sku-b": {"title": "Товар Б", "unit_price": "450.50", "weight_g": 600}}}


def test_two_parcel_groups_recover_and_one_multi_box(monkeypatch, tmp_path):
    monkeypatch.setenv("ONESELL_YANDEX_DELIVERY_REHEARSAL", "1")
    path = tmp_path / "delivery.sqlite"
    profile = context("shipping")
    delivery = installed("shipping", "yandex-delivery")
    door, pickup = shipping_request(), shipping_request("pickup-point")
    with authority("delivery", path) as store:
        quote = delivery.quote_shipping(profile, door)
        assert quote["money"] == money(34550)
        assert [row["gross_g"] for row in quote["masses"]] == [1300, 650]
        assert quote["eta"] == {"min_days": 2, "max_days": 2}
        first, second = shipment(door, quote, "parcel-1"), shipment(door, quote, "parcel-2")
        a = delivery.create_shipment(profile, first)
        assert a["status"] == "created"
        store.switch("drop:offers/confirm", 1)
        assert delivery.create_shipment(profile, second)["status"] == "unknown"
        assert store.count("shipping:shipment-committed") == 2
    with authority("delivery", path) as store:
        delivery = installed("shipping", "yandex-delivery")
        b = delivery.lookup_shipment(profile, second)
        assert b["status"] == "created" and b["tracking_number"] != a["tracking_number"]
        assert a["external_id"] != a["tracking_number"] and b["external_id"] != b["tracking_number"]
        assert delivery.lookup_shipment(context("shipping", "b"), {**first, "external_id": a["external_id"]})["status"] == "unknown"
        assert store.count("shipping:offers/confirm") == 2
        for request, found in [(first, a), (second, b)]:
            label = delivery.label(profile, {**request, "external_id": found["external_id"]})
            assert label["content_type"] == "application/pdf" and label["content"].startswith(b"%PDF-")
        other = context("shipping", "b")
        picked = delivery.quote_shipping(other, pickup)
        assert picked["points"] == [{"id": "test-pickup-1", "label": "ПВЗ", "address": "Москва, Примерная 2"}]
        together = shipment(pickup, picked, "parcel-1", "parcel-2")
        assert delivery.create_shipment(other, together)["status"] == "created"
        assert store.count("shipping:shipment-committed") == 3
        assert store.count("shipping:location/detect") == 1


@pytest.mark.parametrize("switch", ["offer_delta", "offer_wrong_mode", "offer_late"])
def test_mismatched_offer_never_confirms(monkeypatch, tmp_path, switch):
    monkeypatch.setenv("ONESELL_YANDEX_DELIVERY_REHEARSAL", "1")
    delivery = installed("shipping", "yandex-delivery")
    profile = context("shipping")
    door = shipping_request()
    with authority("delivery", tmp_path / "no-drift.sqlite") as store:
        quote = delivery.quote_shipping(profile, door)
        store.switch(switch, 100)
        one = shipment(door, quote, "parcel-1")
        assert delivery.create_shipment(profile, one)["status"] == "failed"
        assert store.count("shipping:offers/confirm") == 0
        assert quote["money"] == money(34550)


def test_quote_is_bound_to_shop_point_and_dispatch(monkeypatch, tmp_path):
    monkeypatch.setenv("ONESELL_YANDEX_DELIVERY_REHEARSAL", "1")
    delivery = installed("shipping", "yandex-delivery")
    profile = context("shipping")
    pickup = shipping_request("pickup-point")
    with authority("delivery", tmp_path / "bound.sqlite") as store:
        quote = delivery.quote_shipping(profile, pickup)
        one = shipment(pickup, quote, "parcel-1")
        with pytest.raises(ValueError, match="shipping_quote_invalid"):
            delivery.create_shipment(context("shipping", "b"), one)
        bad = deepcopy(one)
        bad["dispatch"]["parcels"][0]["gross_g"] = 1299
        with pytest.raises(ValueError, match="shipping_quote_invalid"):
            delivery.create_shipment(profile, bad)
        with pytest.raises(ValueError, match="shipping_quote_invalid"):
            delivery.create_shipment(profile, {**one, "pickup_point_id": "another-point"})
        assert store.count("shipping:offers/create") == 0


def test_stale_equal_refund_response_cannot_confirm_new_intent(monkeypatch, tmp_path):
    monkeypatch.setenv("ONESELL_TBANK_REHEARSAL", "1")
    profile = context("payment")
    bank = installed("payment", "tbank")
    payment = payment_request()
    with authority("bank", tmp_path / "ambiguous.sqlite") as store:
        external = bank.start_payment(profile, payment)["external_id"]
        change_payment(store, profile, external, "CONFIRMED")
        first = refund_request(payment, external, 40000, [row("Товар А", "400.00")])
        second = refund_request(payment, external, 40000, [row("Товар А", "400.00")])
        assert bank.start_refund(profile, first)["status"] == "succeeded"
        store.switch("bank_stale_cancel", 1)
        assert bank.start_refund(profile, second)["status"] == "unknown"
        assert store.count("bank:refund-committed") == 1
        assert bank.lookup_refund(profile, lookup_only(second))["status"] == "unknown"
        assert store.count("bank:Cancel") == 2


def test_offer_cannot_move_deadline_when_quote_is_old():
    from onesell_checkout_yandex_delivery import YandexDeliveryCheckout

    quoted_at = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
    now = quoted_at + timedelta(days=4)
    start, end = now + timedelta(hours=1), now + timedelta(hours=2)
    offers = [{"offer_id": "valid-offer-id", "expires_at": (now + timedelta(minutes=5)).isoformat(),
               "offer_details": {"pricing_total": "200.00 RUB",
                                 "delivery_interval": {"min": start.isoformat(), "max": end.isoformat(),
                                                       "policy": "time_interval"}}}]
    assert YandexDeliveryCheckout._select_offer(offers, "time_interval", 20000, 2, quoted_at, now) is None
