from __future__ import annotations

import json

import pytest

from racegreen.agent.config import ProviderConfig
from racegreen.agent.provider import (
    OpenAICompatibleProvider,
    _parse_openai_tool_call,
    _parse_tool_calls_from_content,
    probe_provider,
)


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
