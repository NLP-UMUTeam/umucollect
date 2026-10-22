from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import requests

APIFY_API_BASE_URL = "https://api.apify.com/v2"

TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "TIMED-OUT", "ABORTED"}

# Fields of the Apify run object kept in the raw payload (`apify_run`): provenance and cost.
RUN_FIELDS = (
    "id",
    "actId",
    "buildId",
    "buildNumber",
    "status",
    "startedAt",
    "finishedAt",
    "defaultDatasetId",
    "usageTotalUsd",
    "chargedEventCounts",
)


class ApifyApiError(RuntimeError):
    """Raised when an Apify API request or Actor run fails.

    `run` holds the run metadata when the failure happened after the run started (a failed or
    aborted run also costs money, so its cost must not be lost).
    """

    def __init__(self, message: str, run: dict[str, Any] | None = None):
        super().__init__(message)
        self.run = run or {}


@dataclass
class ActorRunResult:
    """Items of an Actor run plus the run metadata (id, Actor build, status, cost in USD)."""

    items: list[dict[str, Any]]
    run: dict[str, Any] = field(default_factory=dict)


def run_limits(options: dict[str, Any]) -> dict[str, Any]:
    """Apify run limits from the source options in the YAML (`max_results`, `max_charge_usd`)."""
    limits: dict[str, Any] = {}
    if options.get("max_results") is not None:
        limits["max_items"] = int(options["max_results"])
    if options.get("max_charge_usd") is not None:
        limits["max_charge_usd"] = float(options["max_charge_usd"])
    return limits


class ApifyClient:
    """Minimal Apify API client.

    Actors are started asynchronously and polled until they finish, so runs are not limited to
    the 300 s of the synchronous endpoints, and the run metadata (including its real cost,
    `usageTotalUsd`) is available.
    """

    # Apify fills in the cost of a run a few seconds after it finishes: re-read it this many
    # times, waiting this long between reads, until the cost appears.
    COST_RETRIES = 10
    COST_RETRY_SECONDS = 5

    def __init__(
        self,
        token: str,
        session: requests.Session | None = None,
        sleep=time.sleep,
    ):
        self.token = token
        self.session = session or requests.Session()
        self.sleep = sleep

    def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        headers = {"Authorization": f"Bearer {self.token}", **kwargs.pop("headers", {})}
        response = self.session.request(method, url, headers=headers, **kwargs)

        if not response.ok:
            raise ApifyApiError(
                f"Apify API request failed with status {response.status_code}: {response.text}"
            )

        return response.json()

    def run_actor(
        self,
        actor_id: str,
        actor_input: dict[str, Any] | None = None,
        *,
        timeout_seconds: int = 300,
        memory_mbytes: int | None = None,
        max_items: int | None = None,
        max_charge_usd: float | None = None,
        poll_seconds: int = 60,
    ) -> ActorRunResult:
        """Start an Actor, wait until it finishes and return its dataset items and run metadata.

        If the run does not finish within `timeout_seconds`, it is aborted in Apify (so it stops
        consuming credits) and ApifyApiError is raised.

        `max_items` and `max_charge_usd` are limits enforced by Apify itself (run options
        `maxItems` and `maxTotalChargeUsd`): the Actor stops and nothing beyond them is charged,
        whatever its input says (e.g. replies to comments, which some Actors do not limit).
        """
        actor_api_id = actor_id.replace("/", "~")
        params: dict[str, Any] = {}
        if memory_mbytes is not None:
            params["memory"] = memory_mbytes
        if max_items is not None:
            params["maxItems"] = max_items
        if max_charge_usd is not None:
            params["maxTotalChargeUsd"] = max_charge_usd

        run = self._request(
            "POST",
            f"{APIFY_API_BASE_URL}/acts/{actor_api_id}/runs",
            params=params,
            json=actor_input or {},
            timeout=60,
        )["data"]

        deadline = time.monotonic() + timeout_seconds

        while run.get("status") not in TERMINAL_STATUSES:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                run = self._request(
                    "POST", f"{APIFY_API_BASE_URL}/actor-runs/{run['id']}/abort", timeout=60
                )["data"]
                raise ApifyApiError(
                    f"Actor {actor_id!r} run {run['id']} did not finish in {timeout_seconds} s "
                    f"and was aborted",
                    run={key: run.get(key) for key in RUN_FIELDS},
                )

            wait = int(min(poll_seconds, max(remaining, 1)))
            run = self._request(
                "GET",
                f"{APIFY_API_BASE_URL}/actor-runs/{run['id']}",
                params={"waitForFinish": wait},
                timeout=wait + 30,
            )["data"]

        metadata = {key: run.get(key) for key in RUN_FIELDS}

        if run.get("status") != "SUCCEEDED":
            raise ApifyApiError(
                f"Actor {actor_id!r} run {run.get('id')} finished with status {run.get('status')}",
                run=metadata,
            )

        items = self._request(
            "GET",
            f"{APIFY_API_BASE_URL}/datasets/{run['defaultDatasetId']}/items",
            params={"format": "json"},
            timeout=300,
        )

        if not isinstance(items, list):
            raise ApifyApiError(f"Expected Apify dataset items list, got {type(items).__name__}")

        return ActorRunResult(items=items, run=self._final_cost(run))

    def _final_cost(self, run: dict[str, Any]) -> dict[str, Any]:
        """Re-read a finished run until Apify has filled in its cost (`usageTotalUsd`).

        Apify computes the cost a few seconds (sometimes tens of seconds) after the run ends. A
        run with charged events but cost 0 is not final yet; a run with no charged events after a
        couple of reads (e.g. nothing to charge) is not waited for any longer.
        """
        for attempt in range(self.COST_RETRIES):
            charged = any((run.get("chargedEventCounts") or {}).values())
            if run.get("usageTotalUsd") or (attempt >= 2 and not charged):
                break
            if attempt:
                self.sleep(self.COST_RETRY_SECONDS)
            run = self._request("GET", f"{APIFY_API_BASE_URL}/actor-runs/{run['id']}", timeout=60)[
                "data"
            ]

        return {key: run.get(key) for key in RUN_FIELDS}

    def get_dataset_items_by_url(
        self,
        url: str,
        *,
        timeout_seconds: int = 120,
    ) -> list[dict[str, Any]]:
        """Read all items of a dataset given its API URL (e.g. an Actor's commentsDatasetUrl)."""
        data = self._request(
            "GET",
            url,
            params={"format": "json", "clean": "true"},
            timeout=timeout_seconds,
        )

        if not isinstance(data, list):
            raise ApifyApiError(f"Expected Apify dataset items list, got {type(data).__name__}")

        return data
