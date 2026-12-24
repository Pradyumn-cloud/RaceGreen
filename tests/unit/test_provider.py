from __future__ import annotations

import io
import json
from urllib.error import HTTPError

import pytest

from racegreen.agent.config import ProviderConfig
from racegreen.agent.events import EventStore
from racegreen.agent.models import AgentContext, AgentStatus, ProviderResponse
from racegreen.agent.provider import (
    OpenAICompatibleProvider,
    ProviderError,
    ProviderRateLimited,
    _parse_openai_tool_call,
    _parse_tool_calls_from_content,
    probe_provider,
)
from racegreen.agent.runner import AgentRunner


class _FakeResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._data = json.dumps(payload).encode()

    def read(self, limit: int | None = None) -> bytes:
        return self._data[:limit] if limit is not None else self._data

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


def test_provider_config_requires_model(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RACEGREEN_MODEL", raising=False)
    monkeypatch.setenv("RACEGREEN_CONFIG", str(tmp_path / "missing.json"))
    with pytest.raises(ValueError, match="model"):
        ProviderConfig.from_environment()


def test_local_http_endpoint_is_allowed_without_exposing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RACEGREEN_API_KEY", raising=False)
    provider = OpenAICompatibleProvider(
        endpoint="http://127.0.0.1:11434",
        model="qwen2.5-coder:7b",
    )
    assert provider.endpoint == "http://127.0.0.1:11434/v1/chat/completions"
    assert provider.requires_api_key is False


def test_remote_http_endpoint_is_rejected() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        OpenAICompatibleProvider(endpoint="http://provider.example", model="model")


def test_config_file_supplies_model_and_local_key_policy(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "config.json"
    config.write_text(
        '{"provider_url":"http://192.168.1.20:11434","model":"local-model",'
        '"requires_api_key":false}\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("RACEGREEN_CONFIG", str(config))
    monkeypatch.delenv("RACEGREEN_MODEL", raising=False)
    loaded = ProviderConfig.from_environment()
    assert loaded.model == "local-model"
    assert loaded.requires_api_key is False


def test_openai_tool_call_preserves_call_id() -> None:
    call = _parse_openai_tool_call(
        {
            "id": "call_abc123",
            "type": "function",
            "function": {"name": "edit", "arguments": '{"path":"app.py"}'},
        }
    )
    assert call.name == "edit"
    assert call.call_id == "call_abc123"


def test_content_parsed_tool_call_receives_call_id() -> None:
    calls = _parse_tool_calls_from_content('{"name":"edit","arguments":{"path":"app.py"}}')
    assert len(calls) == 1
    assert calls[0].name == "edit"
    assert calls[0].call_id is not None
    assert calls[0].call_id.startswith("call_")


def test_provider_sets_explicit_user_agent_on_completion_and_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, str]] = []

    def fake_urlopen(request: object, timeout: float | None = None) -> _FakeResponse:
        captured.append(dict(request.header_items()))  # type: ignore[attr-defined]
        return _FakeResponse(
            {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {},
                "data": [],
            }
        )

    monkeypatch.setattr("racegreen.agent.provider.urlopen", fake_urlopen)
    provider = OpenAICompatibleProvider(
        endpoint="https://api.groq.com/openai",
        model="openai/gpt-oss-120b",
        requires_api_key=False,
    )
    assert provider.complete([{"role": "user", "content": "hi"}]).content == "ok"
    assert probe_provider(
        ProviderConfig(
            endpoint="https://api.groq.com/openai",
            model="openai/gpt-oss-120b",
            requires_api_key=False,
        )
    )["reachable"]

    assert len(captured) == 2
    for headers in captured:
        user_agent = next(
            (value for key, value in headers.items() if key.lower() == "user-agent"),
            None,
        )
        assert user_agent is not None
        assert user_agent.startswith("racegreen/")


def _http_error(code: int, body: str, headers: dict[str, str] | None = None) -> HTTPError:
    return HTTPError(
        "https://api.groq.com/openai/v1/chat/completions",
        code,
        "error",
        headers or {},
        io.BytesIO(body.encode()),
    )


def _provider() -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        endpoint="https://api.groq.com/openai",
        model="openai/gpt-oss-120b",
        requires_api_key=False,
    )


def test_provider_retries_transient_429_within_bounded_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    sleeps: list[float] = []

    def fake_urlopen(request: object, timeout: float | None = None) -> _FakeResponse:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise _http_error(429, '{"error":{"type":"rate_limit"}}')
        return _FakeResponse(
            {"choices": [{"message": {"content": "ok"}}], "usage": {}}
        )

    monkeypatch.setattr("racegreen.agent.provider.urlopen", fake_urlopen)
    monkeypatch.setattr("racegreen.agent.provider.time.sleep", sleeps.append)
    assert _provider().complete([{"role": "user", "content": "hi"}]).content == "ok"
    assert calls == 3
    assert sleeps == [0.5, 1.0]


def test_provider_stops_after_max_retries_on_transient_5xx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    sleeps: list[float] = []

    def fake_urlopen(request: object, timeout: float | None = None) -> _FakeResponse:
        nonlocal calls
        calls += 1
        raise _http_error(503, "unavailable")

    monkeypatch.setattr("racegreen.agent.provider.urlopen", fake_urlopen)
    monkeypatch.setattr("racegreen.agent.provider.time.sleep", sleeps.append)
    with pytest.raises(ProviderRateLimited, match="quota_exhausted=False") as exc_info:
        _provider().complete([{"role": "user", "content": "hi"}])
    assert exc_info.value.attempts == 3
    assert calls == 4
    assert sleeps == [0.5, 1.0, 2.0]


def test_provider_does_not_sleep_on_daily_token_quota_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    sleeps: list[float] = []

    def fake_urlopen(request: object, timeout: float | None = None) -> _FakeResponse:
        nonlocal calls
        calls += 1
        raise _http_error(
            429,
            '{"error":{"type":"tokens","message":"Rate limit reached on tokens per day: '
            'Limit 200000. Please try again in 398.304s"}}',
        )

    monkeypatch.setattr("racegreen.agent.provider.urlopen", fake_urlopen)
    monkeypatch.setattr("racegreen.agent.provider.time.sleep", sleeps.append)
    with pytest.raises(ProviderRateLimited) as exc_info:
        _provider().complete([{"role": "user", "content": "hi"}])
    assert exc_info.value.quota_exhausted is True
    assert exc_info.value.retry_after == 398.304
    assert exc_info.value.attempts == 0
    assert calls == 1
    assert sleeps == []


def test_provider_does_not_retry_non_retryable_http_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    sleeps: list[float] = []

    def fake_urlopen(request: object, timeout: float | None = None) -> _FakeResponse:
        nonlocal calls
        calls += 1
        raise _http_error(400, '{"error":{"message":"bad request"}}')

    monkeypatch.setattr("racegreen.agent.provider.urlopen", fake_urlopen)
    monkeypatch.setattr("racegreen.agent.provider.time.sleep", sleeps.append)
    with pytest.raises(ProviderError, match="HTTP Error 400"):
        _provider().complete([{"role": "user", "content": "hi"}])
    assert calls == 1
    assert sleeps == []


def test_agent_records_quota_exhaustion_structured_fields(tmp_path) -> None:
    class QuotaProvider:
        def complete(self, messages: list[dict[str, object]]) -> ProviderResponse:
            raise ProviderRateLimited(
                "provider rate limited: HTTP 429 (quota_exhausted=True, "
                "retry_after_seconds=398.304, retries=0)",
                retry_after=398.304,
                quota_exhausted=True,
                attempts=0,
            )

    events = EventStore(tmp_path / "events.jsonl")
    status = AgentRunner(QuotaProvider(), events).run(
        AgentContext("run-1", "agent-1", str(tmp_path), "Fix app"),
        base_commit="base",
        candidate_dir=tmp_path / "candidates",
    )
    assert status == AgentStatus.PROVIDER_FAILED
    failed = [r for r in events.replay() if r["event"] == "agent_failed"]
    assert len(failed) == 1
    assert failed[0]["error_type"] == "provider_rate_limited"
    assert failed[0]["quota_exhausted"] is True
    assert failed[0]["retry_after_seconds"] == 398.304
    assert failed[0]["attempts"] == 0
