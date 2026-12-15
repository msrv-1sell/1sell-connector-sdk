"""Claim and finish up to one job per polling pass."""

from uuid import uuid4

import httpx

from .client import RETRYABLE_STATUS


class JobRejected(Exception):
    """The handler rejected the job input."""


class JobRetry(Exception):
    """The handler encountered a temporary dependency failure."""


def run_one(queue, handler, *, tenant, channel, job_type, limit=20, lease_seconds=300):
    """Call handler(lease) and return the Jobs API result or an idle status.

    Expected handler failures are reported with fixed codes. Unexpected
    exceptions propagate so Core can reclaim the job after the lease expires.
    """
    for candidate in queue.pending_jobs(job_type, tenant=tenant, channel=channel, limit=limit):
        try:
            lease = queue.claim_job(candidate, claim_id=uuid4(), lease_seconds=lease_seconds)
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 409:
                continue
            raise

        try:
            data = handler(lease)
            outcome = "succeeded"
        except (JobRetry, httpx.TransportError):
            data, outcome = {"code": "dependency_unavailable"}, "retry"
        except JobRejected:
            data, outcome = {"code": "job_input_rejected"}, "failed"
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            data = {"code": "dependency_http_error", "status": status}
            outcome = "retry" if status in RETRYABLE_STATUS else "failed"
        return queue.finish_job(lease, outcome, data=data)
    return {"status": "idle"}
