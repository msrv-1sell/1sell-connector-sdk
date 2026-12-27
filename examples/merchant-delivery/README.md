# Merchant-operated delivery for checkout-adapter/v1

This SDK example provides the existing test-only `merchant-delivery` adapter pinned at `0.1.0.dev1`. Its wheel is identical to the one already checked with the merchant Core follow-up. It calculates a fixed fee and optional free-delivery threshold for one locality per store profile. The store fulfills delivery. The adapter exposes no shipment creation, tracking, labels, or cancellation and requires no credentials or network.

## Operator installation

Use a disposable Core installation with the merchant checkout follow-up. The operator verifies the source archive and wheel with the handoff `SHA256SUMS`, then installs the wheel into Core’s Python environment. For example, from the directory containing the verified wheel:

```sh
python -m pip install --no-deps --no-index ./onesell_merchant_delivery-0.1.0.dev1-py3-none-any.whl
python -m pip check
```

[operator-manifest.example.json](operator-manifest.example.json) records the artifact checksum, exact distribution version and entry point, plus the four Core environment settings for a disposable shop. Core uses the environment values in `core_environment_example`, so the install record itself is stored by the operator. Merge the single pin into the existing installation allowlist and add `shipping:merchant-delivery` only for the intended test shop. Keep existing adapter pins, shop grants and currency scales. Confirm that the test shop is the only one with new access. The merchant entry point must be present in the Core process that loads the catalog.

An authorized seller creates a profile with no secrets and enables it after the check reports `format_only`. The catalog then offers the method to an authenticated, confirmed buyer as `address_source: "saved_account"`. The public quote accepts `destination: {"address_id": 123}` for this method. The buyer selects a saved address owned by that account. The order uses the existing carrier-quote route and stores the accepted delivery as `method: "delivery"`.

## Profile and money

[Field metadata](field-metadata.json) provides bounded RU/EN labels and descriptions for the SDK example and the Admin presentation contract. The two `type: "money"` entries depend on the profile’s `currency` and read `currency_scales[currency]` from the authorized Core profiles response. An available scale of zero is valid, including for JPY. Without a trusted scale, the input stays an integer number of minor units and the UI has no conversion hint. The operator controls the scales. Codes and translated copy cannot set or override a scale.

The adapter’s strict manifest and profile payload still use integer settings. UI metadata stays outside the pinned wheel and is not submitted with the profile. Internally Core and the wheel exchange `{currency,minor_units}`. The client-facing Core quote supplies `{currency,minor_units,scale}`. Core’s catalog and quote are authoritative for the order. The buyer cannot supply a freight fee, subtotal, arbitrary locality or alternate delivery address.

Each profile covers one city or locality inside its configured country. A city can be matched after normalization of case and spaces. The accepted shipping address is taken from the same structured record Core validates. The profile does not perform postal or geographic verification. The fee and optional threshold are integers from 0 to 2,147,483,647. An omitted threshold keeps the fixed fee. Delivery is free at and above a supplied threshold, including zero. The minimum and maximum delivery days range from 0 to 365, with minimum no greater than maximum.

[Fixtures](fixtures/cases.json) include RUB 1,499.99 + 425.99, RUB 1,500.00 with zero delivery, JPY 1,200 + 120 with scale 0, and a wrong locality or country even at the free-delivery threshold. [Schemas](fixtures/merchant-quote.schema.json) describe the adapter inputs and outputs. No fixtures contain real shop or buyer data.

## Reproduce from a clean source archive

Use Python 3.11 and setuptools 79.0.1. Validation tests need pytest and jsonschema. Build and verify from the extracted example directory. The script constructs two clean builds and installs the accepted wheel before running tests.

```sh
python tools/reproduce.py --out ./dist
```

Run the optional Core contract check with a local copy of the exact reviewed Core archive and its independently supplied checksum. Install this wheel into the test Python environment first. The check loads the actual Core validator from that archive and does not start a service or use a database.

```sh
python tools/check_frozen_core.py --archive /path/to/core.tar.gz --sha256 VERIFIED_CORE_SHA256
```

Keep this example separate from the published components and live installations until the joint acceptance is completed.
