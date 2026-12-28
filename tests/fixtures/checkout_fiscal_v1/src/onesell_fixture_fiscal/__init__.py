"""Offline-only fiscal authority for the provider-independent contract test."""
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3


class FiscalFixture:
    def manifest(self):
        return {
            "contract": "checkout-adapter/v1", "kind": "payment", "mode": "test",
            "adapter_id": "fixture-fiscal", "adapter_version": "1.0.1", "title": "Synthetic fiscal authority",
            "countries": ["DE"], "currencies": ["EUR"],
            "methods": [{"id": "test", "title": "Synthetic payment"}],
            "capabilities": ["payment.minor-units", "payment.start", "payment.lookup", "payment.refund",
                             "payment.partial-refund", "payment.fiscal-documents", "payment.fiscal-settlement",
                             "payment.fiscal-delivery-observation"],
            "fields": [{"id": "fiscal-mode", "title": "Synthetic fiscal mode", "type": "select", "required": True,
                        "values": ["off", "sale", "prepayment_and_settlement"]}],
        }

    @staticmethod
    def fiscal_policy(settings):
        mode = settings.get("fiscal-mode")
        if mode not in ("off", "sale", "prepayment_and_settlement"):
            raise ValueError("fixture_policy_invalid")
        return {"mode": mode}

    def check(self, context):
        try:
            self.fiscal_policy(context["settings"])
            self._database_path()
        except (KeyError, ValueError):
            return "rejected"
        return "format_only" if context.get("country") == "DE" and context.get("currency") == "EUR" else "rejected"

    @staticmethod
    def _database_path():
        path = Path(os.environ.get("ONESELL_FISCAL_FIXTURE_DB", ""))
        if not path.is_absolute() or path.suffix != ".sqlite3":
            raise ValueError("fixture_database_required")
        return path

    def _operation(self, context, request, kind, *, create):
        scope = {
            "tenant": context["tenant_id"], "profile": context["profile_id"],
            "version": context["profile_version"], "kind": kind, "operation": request["operation_id"],
        }
        typ = "settlement" if kind == "settlement" else "money"
        money = request["money"]
        if money.get("currency") != "EUR" or type(money.get("minor_units")) is not int or money["minor_units"] <= 0:
            raise ValueError("fixture_money_invalid")
        mode = self.fiscal_policy(context["settings"])["mode"]
        fiscal = request.get("fiscal")
        if create and mode == "off" and fiscal is not None:
            raise ValueError("fixture_fiscal_invalid")
        if create and mode != "off":
            purpose = {"payment": "prepayment" if mode == "prepayment_and_settlement" else "sale",
                       "refund": "refund", "settlement": "settlement"}[kind]
            if (not isinstance(fiscal, dict) or fiscal.get("purpose") != purpose
                    or not isinstance(fiscal.get("email"), str) or not fiscal["email"].endswith("@example.test")
                    or sum(Decimal(line["quantity"]) * Decimal(line["unit_amount"]) * 100
                           for line in fiscal["lines"]) != money["minor_units"]):
                raise ValueError("fixture_fiscal_invalid")
        document = (fiscal or {}).get("document_id") if create else request.get("fiscal_document_id")
        if typ == "settlement" and (mode != "prepayment_and_settlement" or document != request["operation_id"]):
            raise ValueError("fixture_settlement_invalid")
        if typ == "settlement":
            original = request.get("payment_money")
            if (not isinstance(original, dict) or set(original) != {"currency", "minor_units"}
                    or original["currency"] != money["currency"] or type(original["minor_units"]) is not int
                    or original["minor_units"] < money["minor_units"]):
                raise ValueError("fixture_settlement_invalid")
        key = json.dumps(scope, sort_keys=True, separators=(",", ":"))
        external = "fixture-" + sha256(key.encode()).hexdigest()[:32]
        snapshot = {name: request[name] for name in ("order_id", "money", "payment_money", "payment_operation_id",
                    "payment_external_id") if name in request}
        binding = sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        digest = sha256(json.dumps(fiscal, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        with closing(sqlite3.connect(self._database_path())) as database, database:
            database.execute("""CREATE TABLE IF NOT EXISTS effects (
                scope TEXT PRIMARY KEY, binding TEXT NOT NULL, digest TEXT NOT NULL, document TEXT, money INTEGER NOT NULL
            )""")
            if create:
                database.execute("INSERT OR IGNORE INTO effects VALUES (?, ?, ?, ?, ?)",
                                 (key, binding, digest, document, money["minor_units"]))
            record = database.execute("SELECT binding, digest, document, money FROM effects WHERE scope=?", (key,)).fetchone()
        if (record is not None and create and record[:2] != (binding, digest)):
            raise ValueError("fixture_idempotency_conflict")
        found = (record is not None and record[0] == binding and record[2] == document and record[3] == money["minor_units"]
                 and request.get("fiscal_external_id", external) == external
                 and request.get("external_id", external) == external)
        provider_document = None
        if document is not None:
            provider_document = {"document_id": document, "registration_status": "registered" if found else "unknown",
                                 "delivery_status": "delivered" if found and not create else "unknown"}
        if typ == "settlement":
            if found:
                provider_document["fiscal_external_id"] = external
            return provider_document
        out = {"status": "succeeded" if found else "unknown", "external_id": external if found else None,
               "money": money, "receipt_status": "registered" if found and document else None}
        if provider_document is not None:
            out["fiscal_document"] = provider_document
        return out

    def start_payment(self, context, request):
        return self._operation(context, request, "payment", create=True)

    def lookup_payment(self, context, request):
        return self._operation(context, request, "payment", create=False)

    def start_refund(self, context, request):
        return self._operation(context, request, "refund", create=True)

    def lookup_refund(self, context, request):
        return self._operation(context, request, "refund", create=False)

    def issue_fiscal_document(self, context, request):
        return self._operation(context, request, "settlement", create=True)

    def lookup_fiscal_document(self, context, request):
        return self._operation(context, request, "settlement", create=False)


def factory():
    return FiscalFixture()
