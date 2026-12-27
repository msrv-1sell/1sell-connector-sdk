"""Use the authoritative validator from a separately supplied merchant Core archive."""
import argparse
from hashlib import file_digest
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile


PACKAGE_DIR = Path(__file__).resolve().parents[1]
PIN = json.loads((PACKAGE_DIR / "operator-manifest.example.json").read_text())
FIXTURE = json.loads((PACKAGE_DIR / "fixtures/cases.json").read_text())


def sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    if sha256(args.archive) != args.sha256:
        raise ValueError("Core archive does not match the operator’s SHA-256")
    with tempfile.TemporaryDirectory(prefix="onesell-merchant-core-") as directory:
        root = Path(directory)
        with tarfile.open(args.archive) as source:
            path, = [name for name in source.getnames() if name.endswith("/services/checkout_adapters.py")]
            source.extract(path, root, filter="data")
        spec = spec_from_file_location("merchant_frozen_wire", root / path)
        wire = module_from_spec(spec)
        sys.modules[spec.name] = wire
        spec.loader.exec_module(wire)
        os.environ.update(PIN["core_environment_example"])
        assert wire.allowed("merchant-fixture", "shipping", "merchant-delivery")
        assert not wire.allowed("other-fixture", "shipping", "merchant-delivery")
        adapter, manifest = wire.installed("shipping", "merchant-delivery", PIN["package"]["version"])
        assert [row.adapter_id for row in wire.manifests("merchant-fixture")] == ["merchant-delivery"]
        assert wire.manifests("other-fixture") == []
        for example in FIXTURE["cases"]:
            context = FIXTURE["profiles"][example["profile"]]
            wire.check_fields(manifest, context["settings"], context["secrets"])
            currency = context["currency"]
            scale = wire.scale(currency)
            if "error" in example:
                try:
                    adapter.quote_shipping(context, example["request"])
                except ValueError as exc:
                    assert str(exc) == example["error"]
                else:
                    raise AssertionError(f"Unexpected quote for {example['name']}")
            else:
                result = adapter.quote_shipping(context, example["request"])
                quote, masses = wire.shipping_quote(result, capabilities=manifest.capabilities, currency=currency,
                                                   places=scale, parcels=[])
                assert masses == [] and quote.points == []
                assert wire.client_money(currency, wire.minor_amount(quote.amount, scale), scale) == example["money"]
                assert wire.client_money(currency, example["total_minor_units"], scale)["scale"] == scale
            print(f"{example['name']}: OK (Core scale {scale})")


if __name__ == "__main__":
    main()
