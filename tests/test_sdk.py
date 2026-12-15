import json
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx

from onesell_connector_sdk import ConnectorClient, JobRejected, JobRetry, run_one


class ClientTests(unittest.TestCase):
    def test_scoped_queue_rejects_mismatched_response(self):
        def reply(request):
            self.assertEqual(request.headers["Authorization"], "Bearer synthetic-test-key")
            self.assertEqual(request.url.params["type"], "pull_orders")
            return httpx.Response(200, json=[], headers={"X-Tenant-Id": "foreign", "X-Connector-Channel": "example"})

        with ConnectorClient("http://core.test", "synthetic-test-key", transport=httpx.MockTransport(reply)) as client:
            with self.assertRaisesRegex(ValueError, "different tenant or channel"):
                client.pending_jobs("pull_orders", tenant="own", channel="example")

    def test_ambiguous_ack_and_result_replay_identical_bodies(self):
        calls = {}
        job, claim = str(uuid4()), str(uuid4())

        def reply(request):
            body = json.loads(request.content)
            previous = calls.setdefault(request.url.path, [])
            previous.append(body)
            if len(previous) == 1:
                raise httpx.ReadTimeout("synthetic lost reply", request=request)
            if request.url.path.endswith("/ack"):
                return httpx.Response(200, json={"id": job, "claim_id": claim, "attempt": 1})
            return httpx.Response(200, json={"id": job, "attempt": 1, "status": "succeeded"})

        with (ConnectorClient("http://core.test", "synthetic-test-key", transport=httpx.MockTransport(reply)) as client,
              patch("onesell_connector_sdk.client.sleep")):
            lease = client.claim_job({"id": job, "attempt": 0}, claim_id=claim)
            self.assertEqual(client.finish_job(lease, "succeeded", data={"orders": 1})["status"], "succeeded")
        self.assertEqual(calls, {
            f"/internal/v1/jobs/{job}/ack": [{"claim_id": claim, "expected_attempt": 0, "lease_seconds": 300}] * 2,
            f"/internal/v1/jobs/{job}/result": [
                {"claim_id": claim, "attempt": 1, "outcome": "succeeded", "data": {"orders": 1}},
            ] * 2,
        })

    def test_redirect_is_not_followed(self):
        origins = []

        def reply(request):
            origins.append(request.url.host)
            return httpx.Response(307, headers={"Location": "https://foreign.test/receive"})

        with ConnectorClient("http://core.test", "synthetic-test-key", transport=httpx.MockTransport(reply)) as client:
            with self.assertRaises(httpx.HTTPStatusError):
                client.pending_jobs("pull_orders", tenant="own", channel="example")
        self.assertEqual(origins, ["core.test"])


class WorkerTests(unittest.TestCase):
    def test_expected_failures_use_fixed_codes_and_unexpected_failure_bubbles(self):
        class Queue:
            def pending_jobs(self, *args, **kwargs):
                return [{"id": "job", "attempt": 0}]

            def claim_job(self, job, **kwargs):
                return {"id": job["id"], "attempt": 1, "claim_id": str(kwargs["claim_id"])}

            def finish_job(self, lease, outcome, *, data):
                return outcome, data

        def run(handler):
            return run_one(Queue(), handler, tenant="own", channel="example", job_type="pull_orders")

        for exception, outcome, code in [
            (JobRejected("source data"), "failed", "job_input_rejected"),
            (JobRetry("source settings"), "retry", "dependency_unavailable"),
        ]:
            with self.subTest(outcome=outcome):
                def fail(_lease):
                    raise exception
                self.assertEqual(run(fail), (outcome, {"code": code}))

        def crash(_lease):
            raise RuntimeError("fixture crash")

        with self.assertRaises(RuntimeError):
            run(crash)
