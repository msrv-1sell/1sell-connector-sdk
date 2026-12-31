"""Loopback-only acquiring and delivery authorities for PLAN-EXT-029."""

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import sqlite3
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

BANK_PORT = 8411
DELIVERY_PORT = 8412
PDF = b"%PDF-1.4\n% Synthetic label\n%%EOF\n"
TERMINALS = {"store-aDEMO", "store-bDEMO"}
DELIVERY_ACCOUNTS = {"fixture-bearer-a": "fixture-source-a", "fixture-bearer-b": "fixture-source-b"}


class Invalid(Exception):
    pass


def require(condition):
    if not condition:
        raise Invalid("invalid_fixture_request")


def price(dimensions):
    require(set(dimensions) == {"dx", "dy", "dz", "weight_gross"})
    require(all(type(value) is int and value > 0 for value in dimensions.values()))
    return {1300: 20000, 650: 14550}[dimensions["weight_gross"]]


def decimal(value):
    return f"{value // 100}.{value % 100:02d} RUB"


def stamp(value):
    return value.isoformat(timespec="microseconds")


class Store:
    def __init__(self, path):
        self.path = path
        with sqlite3.connect(path) as database:
            database.executescript("""
                CREATE TABLE IF NOT EXISTS objects (
                    tenant TEXT, kind TEXT, id TEXT, body TEXT, PRIMARY KEY (tenant, kind, id)
                );
                CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, value INTEGER);
                CREATE TABLE IF NOT EXISTS switches (name TEXT PRIMARY KEY, value INTEGER);
            """)

    def update(self, operation):
        with sqlite3.connect(self.path, timeout=5) as database:
            database.execute("BEGIN IMMEDIATE")
            return operation(database)

    def switch(self, name, value):
        self.update(lambda db: db.execute("INSERT OR REPLACE INTO switches VALUES (?, ?)", (name, value)))

    def count(self, name):
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT value FROM counters WHERE name=?", (name,)).fetchone()
        return row[0] if row is not None else 0


def read(db, tenant, kind, identity):
    row = db.execute("SELECT body FROM objects WHERE tenant=? AND kind=? AND id=?",
                     (tenant, kind, identity)).fetchone()
    return json.loads(row[0]) if row else None


def write(db, tenant, kind, identity, body):
    db.execute("INSERT OR REPLACE INTO objects VALUES (?, ?, ?, ?)", (tenant, kind, identity, json.dumps(body)))


def bump(db, key):
    db.execute("INSERT INTO counters VALUES (?,1) ON CONFLICT(name) DO UPDATE SET value=value+1", (key,))


def get_switch(db, name, *, consume=False):
    row = db.execute("SELECT value FROM switches WHERE name=?", (name,)).fetchone()
    if row and consume:
        db.execute("DELETE FROM switches WHERE name=?", (name,))
    return row[0] if row else 0


def _receipt(body, total):
    require(set(body) == {"Email", "Taxation", "Items"})
    require(body["Email"].endswith("@example.test"))
    require(body["Taxation"] == "usn_income")
    for item in body["Items"]:
        require(set(item) == {"Name", "Price", "Quantity", "Amount", "Tax", "PaymentMethod", "PaymentObject"})
        require(item["Price"] * item["Quantity"] == item["Amount"])
        require(item["PaymentMethod"] == "full_payment" and item["Tax"] in {"none", "vat10"})
        require(item["PaymentObject"] in {"commodity", "service"})
    require(sum(item["Amount"] for item in body["Items"]) == total)


def _payment_view(row):
    return {key: row[key] for key in ("OrderId", "PaymentId", "Status", "Amount")}


def bank(db, route, body):
    terminal = body.pop("TerminalKey")
    require(terminal in TERMINALS)
    actual_token = body.pop("Token")
    pairs = [(key, value) for key, value in body.items() if not isinstance(value, (dict, list))]
    pairs.extend((("TerminalKey", terminal), ("Password", "synthetic-password")))
    expected_token = sha256("".join(str(value) for _, value in sorted(pairs)).encode("utf-8")).hexdigest()
    require(actual_token == expected_token)
    bump(db, "bank:" + route)
    common = {"TerminalKey": terminal, "Success": True, "ErrorCode": "0"}
    if route == "Init":
        require(set(body) == {"Amount", "OrderId", "PayType", "SuccessURL", "FailURL", "DATA", "Receipt"})
        require(body["PayType"] == "O" and body["DATA"] == {"OperationInitiatorType": "0"})
        require(body["SuccessURL"] == body["FailURL"] and body["SuccessURL"].startswith("https://"))
        _receipt(body["Receipt"], body["Amount"])
        require(read(db, terminal, "order", body["OrderId"]) is None)
        identity = str(uuid4().int % (10 ** 19))
        payment = {"OrderId": body["OrderId"], "PaymentId": identity, "Amount": body["Amount"],
                   "PaidOriginal": body["Amount"], "Status": "NEW"}
        write(db, terminal, "payment", identity, payment)
        write(db, terminal, "order", body["OrderId"], {"id": identity})
        bump(db, "bank:payment-committed")
        return {**common, **_payment_view(payment), "PaymentURL": f"https://securepay.tinkoff.ru/pay/{identity}"}

    if route == "CheckOrder":
        require(set(body) == {"OrderId"})
        order = read(db, terminal, "order", body["OrderId"])
        require(order is not None)
        payment = read(db, terminal, "payment", order["id"])
        return {**common, "OrderId": body["OrderId"], "Payments": [_payment_view(payment)]}

    payment = read(db, terminal, "payment", body["PaymentId"])
    require(payment is not None)
    if route == "GetState":
        require(set(body) == {"PaymentId"})
        return {**common, **_payment_view(payment)}
    if route == "GetQr":
        require(set(body) == {"PaymentId", "PaymentMethod", "DataType"})
        require(body["DataType"] == "PAYLOAD" and body["PaymentMethod"] == "SBP")
        return {**common, "PaymentId": payment["PaymentId"], "Data": "https://qr.nspk.ru/synthetic"}
    require(route == "Cancel")
    require(set(body) in ({"PaymentId", "Amount", "ExternalRequestId", "DATA"},
                          {"PaymentId", "Amount", "ExternalRequestId", "DATA", "Receipt"}))
    key = body["ExternalRequestId"]
    require(body["DATA"] == {"MerchRefundId": key})
    if get_switch(db, "bank_stale_cancel", consume=True):
        stale = db.execute("SELECT body FROM objects WHERE tenant=? AND kind='refund'", (terminal,)).fetchone()
        require(stale is not None)
        response = json.loads(stale[0])
        response.pop("ExternalRequestId")
        return response
    previous = read(db, terminal, "refund", key)
    if previous:
        require(previous["PaymentId"] == body["PaymentId"] and previous["OriginalAmount"] - previous["NewAmount"] == body["Amount"])
        return previous
    require(payment["Status"] in {"CONFIRMED", "PARTIAL_REFUNDED"} and 0 < body["Amount"] <= payment["Amount"])
    if body["Amount"] == payment["PaidOriginal"]:
        require("Receipt" not in body)
    else:
        _receipt(body["Receipt"], body["Amount"])
    before = payment["Amount"]
    payment["Amount"] -= body["Amount"]
    payment["Status"] = "PARTIAL_REFUNDED" if payment["Amount"] else "REFUNDED"
    write(db, terminal, "payment", body["PaymentId"], payment)
    refund = {**common, **_payment_view(payment), "ExternalRequestId": key,
              "OriginalAmount": before, "NewAmount": payment["Amount"]}
    write(db, terminal, "refund", key, refund)
    bump(db, "bank:refund-committed")
    return refund


def _shipping_intent(body, station):
    require(body["source"] == {"platform_station": {"platform_id": station}})
    require(body["billing_info"] == {"payment_method": "already_paid", "delivery_cost": 0})
    tariff = body["last_mile_policy"]
    require(tariff in {"self_pickup", "time_interval"})
    target = body["destination"]
    if tariff == "self_pickup":
        require(target == {"type": "platform_station", "platform_station": {"platform_id": "test-pickup-1"}})
    else:
        require(target["type"] == "custom_location")
        require(target["custom_location"]["details"]["full_address"] == "Москва, Примерная 1")
    require(1 <= len(body["places"]) <= 2 and body["items"])
    places = {row["barcode"] for row in body["places"]}
    require(len(places) == len(body["places"]))
    require({row["place_barcode"] for row in body["items"]} == places)
    require(len({row["article"] for row in body["items"]}) == len(body["items"]))
    require(body["recipient_info"]["phone"] in {"+70000000001", "+12025550131"})
    return sum(price(row["physical_dims"]) for row in body["places"])


def delivery(db, route, body, query, access):
    station = DELIVERY_ACCOUNTS.get(access)
    require(station is not None)
    bump(db, "shipping:" + route)
    if route == "location/detect":
        require(body == {"location": "Москва"})
        return {"variants": [{"address": "Москва", "geo_id": 213}]}
    if route == "pickup-points/list":
        require(body == {"geo_id": 213, "type": "pickup_point", "payment_method": "already_paid"})
        return {"points": [{"id": "test-pickup-1", "type": "pickup_point", "name": "ПВЗ",
                           "address": {"full_address": "Москва, Примерная 2"}}]}
    if route == "pricing-calculator":
        require(body["source"] == {"platform_station_id": station})
        require(body["payment_method"] == "already_paid" and body["client_price"] == 0)
        require(len(body["places"]) == 1)
        dimensions = body["places"][0]["physical_dims"]
        require(body["total_weight"] == dimensions["weight_gross"])
        return {"pricing_total": decimal(price(dimensions)), "delivery_days": 2}
    if route == "offers/create":
        value = _shipping_intent(body, station)
        identity = uuid4().hex
        now = datetime.now(timezone.utc)
        policy = "self_pickup" if get_switch(db, "offer_wrong_mode") else body["last_mile_policy"]
        end = now + timedelta(hours=25) if not get_switch(db, "offer_late") else now + timedelta(days=4)
        write(db, station, "offered", identity, body)
        return {"offers": [{"offer_id": identity, "expires_at": stamp(now + timedelta(minutes=5)),
                            "offer_details": {"pricing_total": decimal(value + get_switch(db, "offer_delta")),
                                              "delivery_interval": {"min": stamp(end - timedelta(hours=1)),
                                                                    "max": stamp(end), "policy": policy}}}]}
    if route == "offers/confirm":
        require(set(body) == {"offer_id"})
        offered = read(db, station, "offered", body["offer_id"])
        require(offered is not None)
        code = offered["info"]["operator_request_id"]
        require(read(db, station, "request_code", code) is None)
        identity = uuid4().hex + "-udp"
        write(db, station, "request_code", code, {"request_id": identity})
        write(db, station, "request", identity, {"request_id": identity, "request": offered,
                                                 "state": {"status": "CREATED"}, "courier_order_id": "track-" + identity[:12]})
        bump(db, "shipping:shipment-committed")
        return {"request_id": identity}
    if route == "request/info":
        require(len(query) == 1)
        if "request_code" in query:
            lookup = read(db, station, "request_code", query["request_code"][0])
            require(lookup is not None)
            identity = lookup["request_id"]
        else:
            identity = query["request_id"][0]
        record = read(db, station, "request", identity)
        require(record is not None)
        return record
    require(route == "request/generate-labels" and set(body) == {"request_ids", "generate_type"})
    require(body["generate_type"] == "one" and len(body["request_ids"]) == 1)
    require(read(db, station, "request", body["request_ids"][0]) is not None)
    return PDF


def _is_bank(path):
    return path.startswith("/v2/")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass

    def _reply(self, status, value):
        data = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/pdf" if isinstance(value, bytes) else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _dispatch(self):
        try:
            url = urlsplit(self.path)
            bank_api = _is_bank(url.path)
            require(bank_api == (self.server.server_port == BANK_PORT))
            prefix = "/v2/" if bank_api else "/api/b2b/platform/"
            require(url.path.startswith(prefix))
            route = url.path.removeprefix(prefix)
            require(self.command == ("GET" if route == "request/info" else "POST"))
            length = int(self.headers.get("Content-Length", "0"))
            require(0 <= length <= 128 * 1024)
            body = json.loads(self.rfile.read(length)) if length else {}
            access = self.headers.get("Authorization", "").removeprefix("Bearer ")

            def transaction(db):
                result = bank(db, route, body) if bank_api else delivery(db, route, body, parse_qs(url.query), access)
                return result, bool(get_switch(db, f"drop:{route}", consume=True))

            result, drop = self.server.store.update(transaction)
            if drop:
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            self._reply(200, result)
        except (Invalid, ValueError, KeyError, TypeError):
            self._reply(422, {"error": "invalid_fixture_request"})

    do_GET = _dispatch
    do_POST = _dispatch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("provider", choices=("bank", "delivery"))
    parser.add_argument("--db", type=Path, required=True)
    args = parser.parse_args()
    if not args.db.is_absolute():
        parser.error("--db must be an absolute disposable path")
    port = BANK_PORT if args.provider == "bank" else DELIVERY_PORT
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.store = Store(args.db)
        server.serve_forever()


if __name__ == "__main__":
    main()
