# 1sell Connector SDK 0.1.1

[MIT license](LICENSE) · [Русский](README.ru.md)

Python client for Core HTTP API 0.1.37 and Connector API 1. The SDK vendors the
MIT-licensed public Core `scripts/connector_client.py` from commit
`92cd27ac126aa07dce44a65444f30e900dd735bc`, with explicit HTTP transport support,
and adds a single-job worker helper. The package needs Python 3.10+ and HTTPX.
It has no runtime dependency on Core sources, the orchestrator, or GitSell.

## Test a fresh clone

Use Python 3.11 and a POSIX shell. The first installation downloads build and runtime dependencies. The tests use mock HTTP responses and need no Core instance or credentials.

```sh
git clone https://github.com/msrv-1sell/1sell-connector-sdk.git
cd 1sell-connector-sdk
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install httpx==0.28.1 .
python -I -m unittest discover -s tests -v
```

## Build and install offline

Use Python 3.10+ and a local wheel directory containing the chosen versions of
`setuptools` (77 or newer), HTTPX and its dependencies. Use the same Python,
wheel directory, file modes and `SOURCE_DATE_EPOCH` to reproduce a wheel. From the SDK
checkout, set `WHEELHOUSE` and `OUT` to absolute paths and run the following commands.

```sh
umask 022
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-1797206400}"
python -m venv "$OUT/sdk-test"
"$OUT/sdk-test/bin/python" -m pip wheel --no-index --find-links "$WHEELHOUSE" \
  --no-deps --wheel-dir "$OUT/dist" .
"$OUT/sdk-test/bin/python" -m pip install --no-index --find-links "$WHEELHOUSE" \
  --find-links "$OUT/dist" onesell-connector-sdk==0.1.1
"$OUT/sdk-test/bin/python" -m pip check
"$OUT/sdk-test/bin/python" -m unittest discover -s tests -v
```

For a source distribution, install PyPA `build` and its dependencies in a
build environment from the same wheel directory. Run
`PIP_NO_INDEX=1 PIP_FIND_LINKS="$WHEELHOUSE" python -m build --sdist --outdir "$OUT/dist"`
and run the wheel command with the resulting archive in place of `.`.
Check that the wheel contains the MIT license and that the source
distribution contains the tests before handing either artifact to a reviewer.

Open `ConnectorClient(core_origin, job_key)` as a context manager and call
`run_one(queue, handler, tenant=..., channel=..., job_type="pull_orders")`.
The handler receives a leased job and returns a small JSON object with its
result. Use `JobRetry` for a temporary failure and `JobRejected` for invalid
input. Unexpected exceptions leave the lease to expire. Choose a lease that
covers the handler run. The server owns retry scheduling. Persist external work
with a stable idempotency key before reporting success, because work can be
delivered again after a crash or expired lease.

The worker uses these Core endpoints.

| Endpoint | Responsibility |
| --- | --- |
| `GET /internal/v1/jobs` | Read the pending list and verify the tenant and channel binding headers |
| `POST /internal/v1/jobs/{id}/ack` | Claim with a unique claim ID and the expected attempt |
| `POST /internal/v1/jobs/{id}/result` | Report the matching claim ID, attempt and outcome |

The HTTP client retries a lost reply using the same body for claim and result.
Plain status updates are deliberately sent once. A 409 while claiming means the
candidate is skipped. A 409 when recording a result is returned to the caller.
The default HTTP transport verifies TLS, ignores proxy environment variables,
and refuses redirects. Use explicit HTTPS for deployed Core connections.

Keep queue and data keys separate. The queue key's role is
`connector:<channel>` for one tenant. Use a separate data key with the minimum
Core role for the operations needed. The SDK also exposes the existing Core
client methods for batch data, order export and import, and signed webhooks.
Queue submission is performed by an operator and is outside the SDK.

## Install from a release

Download the wheel, source archive (`.tar.gz`) and `SHA256SUMS` from [v0.1.1](https://github.com/msrv-1sell/1sell-connector-sdk/releases/tag/v0.1.1) into an empty directory. Activate a fresh virtual environment and run the commands below there. Installing third-party dependencies requires a package index or a local wheel directory.

```sh
sha256sum --check SHA256SUMS && python -m pip install ./onesell_connector_sdk-0.1.1-py3-none-any.whl
python -m pip check
```
