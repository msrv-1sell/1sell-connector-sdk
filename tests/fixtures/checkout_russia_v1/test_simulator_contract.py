from pathlib import Path
import tempfile
import unittest

from server import Invalid, Store, delivery


class FixtureContract(unittest.TestCase):
    def test_location_request_checks_the_provider_field_and_scope(self):
        with tempfile.TemporaryDirectory() as work:
            store = Store(Path(work) / "provider.sqlite")
            address = {"location": "Москва"}
            result = store.update(lambda db: delivery(db, "location/detect", address, {}, "fixture-bearer-a"))
            self.assertEqual(result["variants"][0]["geo_id"], 213)
            for body, token in [({"address": "Москва"}, "fixture-bearer-a"), (address, "other-account")]:
                with self.assertRaises((Invalid, KeyError)):
                    store.update(lambda db: delivery(db, "location/detect", body, {}, token))
            self.assertEqual(store.count("shipping:location/detect"), 1)
