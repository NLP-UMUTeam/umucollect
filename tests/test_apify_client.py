import pytest

from umucollect.connectors.apify.client import ApifyApiError, ApifyClient


class FakeResponse:
    def __init__(self, data, status=200):
        self.data = data
        self.status_code = status
        self.ok = status < 400
        self.text = str(data)

    def json(self):
        return self.data


class FakeApify:
    """Fake Apify API: a run that is RUNNING `polls_until_done` times, then ends in `final`."""

    def __init__(self, final="SUCCEEDED", polls_until_done=1, cost_delay=0, charged=True):
        self.final = final
        self.charged = charged
        self.polls_left = polls_until_done
        self.cost_delay = cost_delay  # reads after finishing before the cost appears
        self.calls = []

    def run(self, status):
        cost_ready = status != "RUNNING" and self.cost_delay <= 0
        return {
            "id": "run1",
            "actId": "act1",
            "buildNumber": "0.0.42",
            "status": status,
            "defaultDatasetId": "ds1",
            "usageTotalUsd": 0.0123 if cost_ready else 0,
            # Apify counts the charged events before it computes their cost.
            "chargedEventCounts": {"result": 3 if status != "RUNNING" and self.charged else 0},
            "unrelated": "dropped",
        }

    def request(self, method, url, **kwargs):
        self.calls.append((method, url.split("/v2/")[1], kwargs.get("params")))
        assert kwargs["headers"]["Authorization"] == "Bearer token"

        if method == "POST" and url.endswith("/acts/user~actor/runs"):
            return FakeResponse({"data": self.run("RUNNING")})
        if method == "GET" and url.endswith("/actor-runs/run1"):
            if self.polls_left > 0:
                self.polls_left -= 1
                return FakeResponse({"data": self.run("RUNNING")})
            run = self.run(self.final)
            self.cost_delay -= 1
            return FakeResponse({"data": run})
        if method == "POST" and url.endswith("/actor-runs/run1/abort"):
            return FakeResponse({"data": self.run("ABORTED")})
        if method == "GET" and url.endswith("/datasets/ds1/items"):
            return FakeResponse([{"id": "a"}, {"id": "b"}])
        raise AssertionError((method, url))


def test_run_actor_waits_and_returns_items_with_cost():
    fake = FakeApify(polls_until_done=2)
    client = ApifyClient("token", session=fake, sleep=lambda seconds: None)

    result = client.run_actor("user/actor", {"x": 1}, timeout_seconds=600)

    assert result.items == [{"id": "a"}, {"id": "b"}]
    assert result.run == {
        "id": "run1",
        "actId": "act1",
        "buildId": None,
        "buildNumber": "0.0.42",
        "status": "SUCCEEDED",
        "startedAt": None,
        "finishedAt": None,
        "defaultDatasetId": "ds1",
        "usageTotalUsd": 0.0123,
        "chargedEventCounts": {"result": 3},
    }
    assert [call[1] for call in fake.calls] == [
        "acts/user~actor/runs",
        "actor-runs/run1",
        "actor-runs/run1",
        "actor-runs/run1",
        "datasets/ds1/items",
    ]


def test_failed_run_keeps_its_cost_in_the_error():
    client = ApifyClient("token", session=FakeApify(final="FAILED"))

    with pytest.raises(ApifyApiError) as failure:
        client.run_actor("user/actor", timeout_seconds=600)

    assert failure.value.run["status"] == "FAILED"
    assert failure.value.run["usageTotalUsd"] == 0.0123


def test_run_over_the_time_limit_is_aborted():
    fake = FakeApify(polls_until_done=10**6)
    client = ApifyClient("token", session=fake)

    with pytest.raises(ApifyApiError) as failure:
        client.run_actor("user/actor", timeout_seconds=0)

    assert "aborted" in str(failure.value)
    assert ("POST", "actor-runs/run1/abort", None) in fake.calls
    assert failure.value.run["status"] == "ABORTED"


def test_cost_is_reread_until_apify_fills_it_in():
    """Apify sets usageTotalUsd a few seconds after the run finishes."""
    fake = FakeApify(polls_until_done=0, cost_delay=2)
    waits = []
    client = ApifyClient("token", session=fake, sleep=waits.append)

    result = client.run_actor("user/actor", timeout_seconds=600)

    assert result.run["usageTotalUsd"] == 0.0123
    assert result.run["chargedEventCounts"] == {"result": 3}
    assert waits  # it waited between reads


def test_cost_that_never_appears_does_not_wait_forever():
    fake = FakeApify(polls_until_done=0, cost_delay=10**6)
    client = ApifyClient("token", session=fake, sleep=lambda seconds: None)

    result = client.run_actor("user/actor", timeout_seconds=600)

    assert result.run["usageTotalUsd"] == 0
    reads = [call for call in fake.calls if call[1] == "actor-runs/run1"]
    assert len(reads) == 1 + ApifyClient.COST_RETRIES


def test_run_with_nothing_charged_is_not_waited_for():
    fake = FakeApify(polls_until_done=0, cost_delay=10**6, charged=False)
    client = ApifyClient("token", session=fake, sleep=lambda seconds: None)

    result = client.run_actor("user/actor", timeout_seconds=600)

    assert result.run["usageTotalUsd"] == 0
    reads = [call for call in fake.calls if call[1] == "actor-runs/run1"]
    assert len(reads) == 3  # the finished run and two more reads


def test_run_limits_are_sent_to_apify():
    from umucollect.connectors.apify.client import run_limits

    fake = FakeApify(polls_until_done=0)
    client = ApifyClient("token", session=fake, sleep=lambda _: None)
    client.run_actor("user/actor", {}, **run_limits({"max_results": "20", "max_charge_usd": 0.5}))

    start = fake.calls[0]
    assert start[:2] == ("POST", "acts/user~actor/runs")
    assert start[2] == {"maxItems": 20, "maxTotalChargeUsd": 0.5}
    assert run_limits({}) == {}
