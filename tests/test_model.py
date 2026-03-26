from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from pydantic_ai.messages import ModelResponse
from pydantic_ai.models import ModelRequestParameters

from pydanticai_codex_oauth.model import CodexOAuthModel, build_model_settings
from pydanticai_codex_oauth.store import CodexOAuthCredential


def _credential() -> CodexOAuthCredential:
    return CodexOAuthCredential(
        type="oauth",
        provider="openai-codex",
        access="access-token",
        refresh="refresh-token",
        expires=9999999999999,
        account_id="acct-123",
    )


def test_build_model_settings_merges_headers_and_forces_openai_store_false() -> None:
    settings = build_model_settings(
        _credential(),
        base_settings={
            "extra_headers": {"x-test-header": "present"},
            "openai_store": True,
            "temperature": 0.2,
        },
    )

    assert settings["openai_store"] is False
    assert settings["temperature"] == 0.2
    assert settings["extra_headers"]["x-test-header"] == "present"
    assert settings["extra_headers"]["chatgpt-account-id"] == "acct-123"
    assert settings["extra_headers"]["OpenAI-Beta"] == "responses=experimental"


def test_request_uses_stream_delegate_for_non_stream_calls() -> None:
    expected = ModelResponse(parts=[], model_name="gpt-5.4")
    stream_consumed = {"value": False}
    captured_settings: dict[str, object] = {}
    model = CodexOAuthModel(store_dir=Path("/tmp/unused"))

    async def fake_resolve_credential() -> CodexOAuthCredential:
        return _credential()

    class FakeStream:
        def __aiter__(self):
            async def iterator():
                stream_consumed["value"] = True
                if False:
                    yield None

            return iterator()

        def get(self) -> ModelResponse:
            return expected

    class FakeDelegate:
        @asynccontextmanager
        async def request_stream(self, messages, model_settings, model_request_parameters, run_context=None):
            assert messages == []
            assert model_settings is None
            assert isinstance(model_request_parameters, ModelRequestParameters)
            yield FakeStream()

    def fake_build_delegate(credential: CodexOAuthCredential, settings):
        captured_settings.update(settings or {})
        return FakeDelegate()

    model._resolve_credential = fake_resolve_credential  # type: ignore[method-assign]
    model._build_delegate = fake_build_delegate  # type: ignore[method-assign]

    response = asyncio.run(model.request([], None, ModelRequestParameters()))

    assert response is expected
    assert stream_consumed["value"] is True
    assert captured_settings["openai_store"] is False
