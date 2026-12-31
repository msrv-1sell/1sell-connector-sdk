# PLAN-EXT-029 · Synthetic HTTP replay

The two loopback authorities implement a narrow test subset of the documented T-Bank Acquiring v2 and Yandex Delivery Russia APIs. They use independent SQLite files. Run both in the same isolated network namespace as Core and keep the databases across provider and Core restarts. Only synthetic configuration is supported.

- Bank: `python server.py bank --db /absolute/disposable/bank.sqlite`, port 8411.
- Delivery: `python server.py delivery --db /absolute/disposable/delivery.sqlite`, port 8412.
- Install the SHA-verified adapter wheels and set `ONESELL_TBANK_REHEARSAL=1` and `ONESELL_YANDEX_DELIVERY_REHEARSAL=1` in the rehearsal process. Test profiles are in test_http_wheels.py. Each server rejects another store's operation.

Run `./replay.sh /absolute/path/to/verified-wheels` with Python, pytest, httpx and Linux user and network namespaces available. The outer process installs wheels offline and the inner process enables only loopback. A switch in a disposable provider database simulates an HTTP disconnect after commit. Its monetary or shipping record survives process replacement. The test reads counters by fixed endpoint names and contains no diagnostic export of request bodies.
