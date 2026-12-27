from copy import deepcopy
from datetime import datetime, timezone
from importlib.metadata import entry_points
from pathlib import Path
import json

from jsonschema import Draft202012Validator
import pytest


ROOT = Path(__file__).parents[1]
FIXTURE = json.loads((ROOT / "fixtures/cases.json").read_bytes())
SHAPE = json.loads((ROOT / "fixtures/merchant-quote.schema.json").read_bytes())
INSTALL = json.loads((ROOT / "operator-manifest.example.json").read_bytes())
METADATA = json.loads((ROOT / "field-metadata.json").read_bytes())
RUB = FIXTURE["profiles"]["rub"]


def validate(name, data):
    Draft202012Validator({**SHAPE, "$ref": "#/$defs/" + name}).validate(data)


@pytest.fixture
def adapter():
    package = INSTALL["package"]
    point, = entry_points(group=package["group"], name=package["entry_point"])
    assert point.dist.version == package["version"]
    assert point.dist.metadata["Name"] == package["distribution"]
    return point.load()()


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda case: case["name"])
def test_operator_examples_use_exact_minor_units(adapter, case):
    Draft202012Validator.check_schema(SHAPE)
    context = FIXTURE["profiles"][case["profile"]]
    request = case["request"]
    validate("settings", context["settings"])
    validate("request", request)
    assert adapter.check(context) == "format_only"
    if "error" in case:
        with pytest.raises(ValueError, match=f"^{case['error']}$"):
            adapter.quote_shipping(context, request)
        return
    answer = adapter.quote_shipping(context, request)
    validate("result", answer)
    currency_scale = FIXTURE["catalog"]["currency_scales"][context["currency"]]
    assert {**answer["money"], "scale": currency_scale} == case["money"]
    assert answer["money"]["minor_units"] + request["subtotal_money"]["minor_units"] == case["total_minor_units"]
    assert answer["eta"] == {"min_days": 1, "max_days": 2} and answer["points"] == []
    assert datetime.fromisoformat(answer["expires_at"]) > datetime.now(timezone.utc)


def test_presentation_metadata_matches_manifest_without_expanding_operator_wire(adapter):
    manifest = adapter.manifest()
    assert manifest["capabilities"] == ["shipping.quote", "shipping.eta", "shipping.merchant-quote"]
    assert manifest["methods"] == [{"id": "door", "title": "Merchant delivery", "delivery_mode": "door"}]
    assert not any(hasattr(adapter, method) for method in ("create_shipment", "lookup_shipment", "cancel_shipment", "label"))
    assert METADATA["adapter_id"] == manifest["adapter_id"]
    assert METADATA["adapter_version"] == manifest["adapter_version"]
    fields = {field["id"]: field for field in manifest["fields"]}
    assert METADATA["fields"].keys() == fields.keys()
    assert {name for name, field in METADATA["fields"].items() if field["type"] == "money"} == {
        "fee-minor-units", "free-from-minor-units",
    }
    for name, field in METADATA["fields"].items():
        assert field["wire_type"] == fields[name]["type"]
        assert field["required"] is fields[name]["required"]
        assert all(set(field[prop]) == {"ru", "en"} for prop in ("label", "help"))
        assert all(text.isprintable() and 0 < len(text) <= 512 and "<" not in text and ">" not in text
                   for prop in ("label", "help") for text in field[prop].values())
        if field["type"] == "money":
            assert (field["depends_on"], field["scale_field"], field["unit"]) == (
                "currency", "currency_scales", "minor_units",
            )
            assert (field["minimum"], field["maximum"]) == (0, 2_147_483_647)
            assert all(key not in fields[name] for key in ("depends_on", "scale_field", "unit"))
    assert FIXTURE["catalog"]["currency_scales"]["JPY"] == 0


@pytest.mark.parametrize("value", [-1, 150000.0, "150000", None, True, 10**12])
def test_subtotal_requires_integer_minor_units(adapter, value):
    request = FIXTURE["cases"][0]["request"]
    with pytest.raises(ValueError, match="^shipping_merchant_quote_invalid$"):
        adapter.quote_shipping(RUB, dict(request, subtotal_money={"currency": "RUB", "minor_units": value}))


def test_quote_cannot_replace_server_currency_method_fee_or_add_scale(adapter):
    request = FIXTURE["cases"][0]["request"]
    for fields in (
        {"subtotal_money": {"currency": "JPY", "minor_units": 150000}},
        {"subtotal_money": {"currency": "RUB", "minor_units": 150000, "scale": 2}},
        {"method_id": "carrier-courier"},
        {"fee_minor_units": 0},
        {"destination": {"country": "RU", "locality": "Новосибирск", "display": "arbitrary"}},
    ):
        with pytest.raises(ValueError, match="^shipping_merchant_quote_invalid$"):
            adapter.quote_shipping(RUB, dict(request, **fields))


def test_blank_threshold_and_zero_fee_have_distinct_meanings(adapter):
    profile = deepcopy(RUB)
    request = FIXTURE["cases"][1]["request"]
    profile["settings"].pop("free-from-minor-units")
    assert adapter.quote_shipping(profile, request)["money"]["minor_units"] == 42599
    profile["settings"]["free-from-minor-units"] = 0
    assert adapter.quote_shipping(profile, request)["money"]["minor_units"] == 0
    profile["settings"].pop("free-from-minor-units")
    profile["settings"]["fee-minor-units"] = 0
    assert adapter.quote_shipping(profile, request)["money"]["minor_units"] == 0


@pytest.mark.parametrize("field,value", [
    ("fee-minor-units", -1), ("free-from-minor-units", None), ("max-days", 0), ("zone-locality", "   "),
])
def test_invalid_profile_is_rejected(adapter, field, value):
    profile = deepcopy(RUB)
    profile["settings"][field] = value
    assert adapter.check(profile) == "rejected"


def test_no_provider_secrets_are_accepted(adapter):
    assert adapter.check(dict(RUB, secrets={"unexpected": "fixture"})) == "rejected"
