from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import time
from typing import Any, cast

from openai import AsyncOpenAI
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.openai import OpenAIResponsesModel, OpenAIResponsesModelSettings
from pydantic_ai.profiles import ModelProfileSpec
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings, merge_model_settings
from pydantic_ai.tools import RunContext

from .auth import refresh_credential, resolve_access_token
from .store import CodexOAuthCredential

DEFAULT_CODEX_MODEL = "gpt-5.4"
CODEX_BASE_URL = "https://chatgpt.com/backend-api/codex/"
DEFAULT_INSTRUCTIONS = (
    "You are a helpful coding assistant. Follow the user's request directly and answer concisely."
)


def build_openai_client(credential: CodexOAuthCredential) -> AsyncOpenAI:
    if not credential.account_id:
        raise ValueError("Codex account_id is missing. Re-import auth with a token that includes chatgpt_account_id.")

    return AsyncOpenAI(api_key=credential.access, base_url=CODEX_BASE_URL)


def build_model_settings(
    credential: CodexOAuthCredential,
    *,
    base_settings: ModelSettings | None = None,
) -> OpenAIResponsesModelSettings:
    settings = dict(base_settings or {})
    extra_headers = dict(settings.get("extra_headers") or {})
    extra_headers.update(
        {
            "chatgpt-account-id": credential.account_id or "",
            "OpenAI-Beta": "responses=experimental",
            "originator": "pi",
        }
    )
    settings["extra_headers"] = extra_headers
    settings["openai_store"] = False
    return cast(OpenAIResponsesModelSettings, settings)


class CodexOAuthModel(Model):
    def __init__(
        self,
        model_name: str = DEFAULT_CODEX_MODEL,
        *,
        credential: CodexOAuthCredential | None = None,
        profile_id: str | None = None,
        store_dir: Path | None = None,
        settings: ModelSettings | None = None,
        profile: ModelProfileSpec | None = None,
    ) -> None:
        super().__init__(settings=settings, profile=profile)
        self._configured_model_name = model_name
        self._credential = credential
        self._profile_id = profile_id
        self._store_dir = store_dir

    @property
    def model_name(self) -> str:
        return self._configured_model_name

    @property
    def system(self) -> str:
        return "openai"

    @property
    def base_url(self) -> str | None:
        return CODEX_BASE_URL

    async def _resolve_credential(self) -> CodexOAuthCredential:
        if self._credential is None:
            resolved = await resolve_access_token(profile_id=self._profile_id, store_dir=self._store_dir)
            return resolved.credential

        if self._credential.expires <= int(time.time() * 1000):
            self._credential = await refresh_credential(self._credential)
        if self._credential.expires <= 0:
            raise RuntimeError("Codex OAuth credential is missing an expiry timestamp.")
        return self._credential

    def _build_delegate(
        self,
        credential: CodexOAuthCredential,
        settings: ModelSettings | None,
    ) -> OpenAIResponsesModel:
        return OpenAIResponsesModel(
            self.model_name,
            provider=OpenAIProvider(openai_client=build_openai_client(credential)),
            settings=settings,
            profile=self._profile,
        )

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        credential = await self._resolve_credential()
        resolved_settings = build_model_settings(
            credential,
            base_settings=merge_model_settings(self.settings, model_settings),
        )
        delegate = self._build_delegate(credential, resolved_settings)
        async with delegate.request_stream(messages, None, model_request_parameters) as response:
            async for _ in response:
                pass
            return response.get()

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ):
        credential = await self._resolve_credential()
        resolved_settings = build_model_settings(
            credential,
            base_settings=merge_model_settings(self.settings, model_settings),
        )
        delegate = self._build_delegate(credential, resolved_settings)
        async with delegate.request_stream(
            messages,
            None,
            model_request_parameters,
            run_context=run_context,
        ) as response:
            yield response


def create_codex_agent(
    *,
    model_name: str = DEFAULT_CODEX_MODEL,
    instructions: str = DEFAULT_INSTRUCTIONS,
    profile_id: str | None = None,
    store_dir: Path | None = None,
    settings: ModelSettings | None = None,
) -> Agent:
    return Agent(
        model=CodexOAuthModel(
            model_name=model_name,
            profile_id=profile_id,
            store_dir=store_dir,
            settings=settings,
        ),
        instructions=instructions,
    )
