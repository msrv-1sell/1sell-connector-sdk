"""Pure merchant delivery quotation from an already verified Core snapshot."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unicodedata import normalize
from uuid import uuid4


_CAPABILITY = "shipping.merchant-quote"
_PROFILE_MONEY_LIMIT = 2_147_483_647
_ORDER_MONEY_LIMIT = 999_999_999_999

_MANIFEST = {
    "contract": "checkout-adapter/v1", "kind": "shipping", "mode": "test",
    "adapter_id": "merchant-delivery", "adapter_version": "0.1.0.dev1",
    "title": "Merchant delivery", "capabilities": ["shipping.quote", "shipping.eta", _CAPABILITY],
    "countries": ["RU", "DE", "JP"], "currencies": ["RUB", "EUR", "JPY"],
    "methods": [{"id": "door", "title": "Merchant delivery", "delivery_mode": "door"}],
    "fields": [
        {"id": "zone-locality", "title": "Service locality", "type": "text", "required": True},
        {"id": "fee-minor-units", "title": "Fixed fee in minor units", "type": "integer", "required": True},
        {"id": "free-from-minor-units", "title": "Free from this subtotal in minor units",
         "type": "integer", "required": False},
        {"id": "min-days", "title": "Earliest delivery day", "type": "integer", "required": True},
        {"id": "max-days", "title": "Latest delivery day", "type": "integer", "required": True},
    ],
}
_REQUIRED = {f["id"] for f in _MANIFEST["fields"] if f["required"]}
_ALLOWED = {f["id"] for f in _MANIFEST["fields"]}


def _locality(value, code):
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or not value.isprintable():
        raise ValueError(code)
    normalized = normalize("NFC", " ".join(value.split()).casefold())
    if not normalized:
        raise ValueError(code)
    return normalized


def _integer(value, maximum, code):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(code)
    return value


def _settings(context):
    invalid = "shipping_merchant_profile_invalid"
    settings = context.get("settings")
    if (context.get("country") not in _MANIFEST["countries"] or context.get("currency") not in _MANIFEST["currencies"]
            or not isinstance(settings, dict) or not _REQUIRED <= settings.keys() <= _ALLOWED
            or context.get("secrets") != {}):
        raise ValueError(invalid)
    locality = _locality(settings["zone-locality"], invalid)
    fee = _integer(settings["fee-minor-units"], _PROFILE_MONEY_LIMIT, invalid)
    threshold = (
        _integer(settings["free-from-minor-units"], _PROFILE_MONEY_LIMIT, invalid)
        if "free-from-minor-units" in settings else None
    )
    earliest = _integer(settings["min-days"], 365, invalid)
    latest = _integer(settings["max-days"], 365, invalid)
    if earliest > latest:
        raise ValueError(invalid)
    return locality, fee, threshold, earliest, latest


class MerchantDelivery:
    def manifest(self):
        return deepcopy(_MANIFEST)

    def check(self, context):
        try:
            _settings(context)
        except ValueError:
            return "rejected"
        return "format_only"

    def quote_shipping(self, context, request):
        locality, fee, threshold, earliest, latest = _settings(context)
        invalid = "shipping_merchant_quote_invalid"
        if (not isinstance(request, dict) or set(request) != {"method_id", "subtotal_money", "destination"}
                or request["method_id"] != "door"):
            raise ValueError(invalid)
        destination, money = request["destination"], request["subtotal_money"]
        if not isinstance(destination, dict) or set(destination) != {"country", "locality"}:
            raise ValueError(invalid)
        destination_locality = _locality(destination["locality"], invalid)
        if destination["country"] != context["country"] or destination_locality != locality:
            raise ValueError("shipping_destination_out_of_zone")
        if not isinstance(money, dict) or set(money) != {"currency", "minor_units"} or money["currency"] != context["currency"]:
            raise ValueError(invalid)
        subtotal = _integer(money["minor_units"], _ORDER_MONEY_LIMIT, invalid)
        amount = 0 if threshold is not None and subtotal >= threshold else fee
        expiry = datetime.now(timezone.utc) + timedelta(minutes=5)
        return {
            "quote_ref": f"merchant-{uuid4().hex}",
            "money": {"currency": context["currency"], "minor_units": amount},
            "expires_at": expiry.isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "eta": {"min_days": earliest, "max_days": latest},
            "points": [],
        }


def factory():
    return MerchantDelivery()
