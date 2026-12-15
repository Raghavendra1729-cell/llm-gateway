import json
import time

import httpx
import pytest

pytestmark = pytest.mark.integration

BODY = {"model": "mock-1", "messages": [{"role": "user", "content": "hello there friend"}]}


def stream_lines(url: str, body: dict, headers: dict | None = None) -> list[str]:
    lines = []
    with httpx.stream("POST", f"{url}/v1/chat/completions", json=body, headers=headers) as r:
        for line in r.iter_lines():
            if line:
                lines.append(line)
    return lines


def test_stream_with_include_usage(mock):
    body = BODY | {"stream": True, "max_tokens": 4, "stream_options": {"include_usage": True}}
    lines = stream_lines(mock.url, body)
    assert lines[-1] == "data: [DONE]"
    last = json.loads(lines[-2].removeprefix("data: "))
    assert last["choices"] == []
    assert last["usage"]["completion_tokens"] == 4
    content = [json.loads(line[6:]) for line in lines[:-2]]
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in content)
    assert len(text.split()) == 4


def test_fail_after_tokens_drops_without_done(mock):
    mock.set_behaviour(fail_after_tokens=2)
    body = BODY | {"stream": True, "max_tokens": 10}
    lines = []
    url = f"{mock.url}/v1/chat/completions"
    with pytest.raises(httpx.RemoteProtocolError), httpx.stream("POST", url, json=body) as r:
        for line in r.iter_lines():
            lines.append(line)
    assert "data: [DONE]" not in lines
    assert mock.stats()["completion_tokens_sent"] == 2


def test_cancelled_stream_counts_only_tokens_sent(mock):
    mock.set_behaviour(tokens_per_second=20)
    body = BODY | {"stream": True, "max_tokens": 60}
    with httpx.stream("POST", f"{mock.url}/v1/chat/completions", json=body) as r:
        seen = 0
        for line in r.iter_lines():
            if line.startswith("data:") and '"content"' in line:
                seen += 1
            if seen == 3:
                break
    deadline = time.monotonic() + 3
    while mock.stats()["cancelled"] == 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    stats = mock.stats()
    assert stats["cancelled"] == 1
    assert stats["completed"] == 0
    assert 3 <= stats["completion_tokens_sent"] < 20
    assert stats["active"] == 0


def test_reset_clears_stats_and_behaviour(mock):
    mock.set_behaviour(down=True)
    httpx.post(f"{mock.url}/v1/chat/completions", json=BODY)
    mock.reset()
    assert mock.stats()["requests"] == 0
    assert httpx.get(f"{mock.url}/health").status_code == 200
