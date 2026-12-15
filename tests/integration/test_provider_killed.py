import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from tests.conftest import ADMIN_KEY, HTTP_TIMEOUT, chat_body, create_key, usage_rows

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]
RUN_SECONDS = 6
KILL_AFTER_SECONDS = 2
WORKERS = 8


class MockProcess:
    def __init__(self, env: dict[str, str]):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        self.url = f"http://127.0.0.1:{port}"
        self.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "mock_provider.app:create_mock_app",
                "--factory",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            cwd=ROOT,
            env=os.environ | env,
        )
        self._wait_until_up()

    def _wait_until_up(self) -> None:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{self.url}/health", timeout=1).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.1)
        raise RuntimeError("mock provider process did not start")

    def stats(self) -> dict:
        return httpx.get(f"{self.url}/_mock/stats", timeout=HTTP_TIMEOUT).json()

    def set_behaviour(self, **changes) -> None:
        httpx.post(f"{self.url}/_mock/behaviour", json=changes, timeout=HTTP_TIMEOUT)

    def kill(self) -> None:
        self.proc.kill()
        self.proc.wait()


@pytest.fixture
def mock_process():
    started: list[MockProcess] = []

    def start(**env: str) -> MockProcess:
        started.append(MockProcess(env))
        return started[-1]

    yield start
    for process in started:
        if process.proc.poll() is None:
            process.kill()


async def test_killing_a_provider_under_load_costs_no_client_errors(
    mock_process, start_mocks, make_gateway
):
    a = mock_process(MOCK_LATENCY_MS="30")
    (b,) = start_mocks(1)
    gw = make_gateway([a.url, b.url], health_interval_s=0.5)
    key = (await create_key(gw, rpm_limit=1_000_000))["key"]
    answers: list[tuple[float, int, str]] = []
    stop = asyncio.Event()

    async def worker(client: httpx.AsyncClient) -> None:
        while not stop.is_set():
            r = await client.post(
                f"{gw.url}/v1/chat/completions",
                json=chat_body(max_tokens=8),
                headers={"Authorization": f"Bearer {key}"},
            )
            answers.append((time.monotonic(), r.status_code, r.headers.get("x-gateway-provider")))
            await asyncio.sleep(0.02)

    marked_down: list[float] = []

    async def watch_health(client: httpx.AsyncClient) -> None:
        while not marked_down:
            r = await client.get(f"{gw.url}/admin/providers", headers={"X-Admin-Key": ADMIN_KEY})
            if r.json()[0]["state"] == "down":
                marked_down.append(time.monotonic())
            await asyncio.sleep(0.02)

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        workers = [asyncio.create_task(worker(client)) for _ in range(WORKERS)]
        await asyncio.sleep(KILL_AFTER_SECONDS)
        a_before = a.stats()
        killed_at = time.monotonic()
        a.kill()
        watcher = asyncio.create_task(watch_health(client))
        await asyncio.sleep(RUN_SECONDS - KILL_AFTER_SECONDS)
        stop.set()
        await asyncio.gather(*workers)
        watcher.cancel()

    assert answers and all(status == 200 for _, status, _ in answers)
    from_a = [t for t, _, provider in answers if provider == "mock"]
    from_b = [t for t, _, provider in answers if provider == "mock1"]
    assert from_a and from_b
    last_a_ms = (max(from_a) - killed_at) * 1000
    first_b_after_ms = (min(t for t in from_b if t > killed_at) - killed_at) * 1000
    down_ms = (marked_down[0] - killed_at) * 1000 if marked_down else None
    print(
        f"\nkill timings: last answer from A {last_a_ms:.0f} ms after the kill, "
        f"first answer from B after the kill {first_b_after_ms:.0f} ms, "
        f"health marked A down {down_ms if down_ms is None else round(down_ms)} ms after the kill"
    )
    assert last_a_ms < 1000
    assert down_ms is not None and down_ms < 3000

    rows = await usage_rows(len(answers), timeout=15)
    assert len(rows) == len(answers)
    assert {r["status"] for r in rows} == {"ok"}
    a_tokens = sum(r["completion_tokens"] for r in rows if r["provider"] == "mock")
    b_rows = [r for r in rows if r["provider"] == "mock1"]
    assert a_tokens >= a_before["completion_tokens_sent"]
    b_stats = b.stats()
    assert b_stats["requests"] == b_stats["completed"] == len(b_rows)
    assert sum(r["completion_tokens"] for r in b_rows) == b_stats["completion_tokens_sent"]


async def test_stream_in_flight_when_the_provider_is_killed(
    mock_process, start_mocks, make_gateway
):
    a = mock_process()
    a.set_behaviour(tokens_per_second=5)
    (b,) = start_mocks(1)
    gw = make_gateway([a.url, b.url])
    key = (await create_key(gw))["key"]
    lines: list[str] = []
    async with (
        httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client,
        client.stream(
            "POST",
            f"{gw.url}/v1/chat/completions",
            json=chat_body(stream=True, max_tokens=30),
            headers={"Authorization": f"Bearer {key}"},
        ) as r,
    ):
        assert r.headers["x-gateway-provider"] == "mock"
        async for line in r.aiter_lines():
            if not line:
                continue
            lines.append(line)
            if len(lines) == 1:
                a.kill()
    assert lines[-1] == "data: [DONE]"
    assert json.loads(lines[-2][6:])["error"]["code"] == "upstream_error"
    row = (await usage_rows(1))[0]
    assert row["status"] == "stream_error" and row["provider"] == "mock"
    assert b.stats()["requests"] == 0
