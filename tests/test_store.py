from __future__ import annotations

import os
import stat
from pathlib import Path

from pydanticai_codex_oauth.store import (
    CodexOAuthCredential,
    get_auth_store_path,
    load_store,
    resolve_store_dir,
    upsert_profile,
)


def test_resolve_store_dir_prefers_explicit_path(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PYDANTICAI_CODEX_OAUTH_HOME", str(tmp_path / "ignored"))

    resolved = resolve_store_dir(tmp_path / "custom-store")

    assert resolved == tmp_path / "custom-store"


def test_resolve_store_dir_uses_environment_variable(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PYDANTICAI_CODEX_OAUTH_HOME", str(tmp_path / "env-store"))

    resolved = resolve_store_dir()

    assert resolved == tmp_path / "env-store"
    assert get_auth_store_path() == tmp_path / "env-store" / "auth-store.json"


def test_upsert_profile_persists_current_profile(tmp_path: Path) -> None:
    credential = CodexOAuthCredential(
        type="oauth",
        provider="openai-codex",
        access="access-token",
        refresh="refresh-token",
        expires=123,
        email="user@example.com",
        account_id="acct-123",
    )

    upsert_profile("openai-codex:user@example.com", credential, store_dir=tmp_path)
    store = load_store(tmp_path)

    assert store.current_profile_id == "openai-codex:user@example.com"
    assert store.profiles["openai-codex:user@example.com"].account_id == "acct-123"


def test_upsert_profile_uses_restrictive_permissions(tmp_path: Path) -> None:
    if os.name == "nt":
        return

    credential = CodexOAuthCredential(
        type="oauth",
        provider="openai-codex",
        access="access-token",
        refresh="refresh-token",
        expires=123,
    )

    upsert_profile("openai-codex:default", credential, store_dir=tmp_path / "secure-store")

    store_dir_mode = stat.S_IMODE((tmp_path / "secure-store").stat().st_mode)
    store_file_mode = stat.S_IMODE(get_auth_store_path(tmp_path / "secure-store").stat().st_mode)

    assert store_dir_mode == 0o700
    assert store_file_mode == 0o600
