from __future__ import annotations

import asyncio
import json
import os
import stat
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TypeVar


@dataclass
class CodexOAuthCredential:
    type: str
    provider: str
    access: str
    refresh: str
    expires: int
    email: str | None = None
    account_id: str | None = None


@dataclass
class AuthStore:
    version: int
    profiles: dict[str, CodexOAuthCredential]
    current_profile_id: str | None = None


STORE_ENV_VAR = "PYDANTICAI_CODEX_OAUTH_HOME"
DEFAULT_STORE_DIRNAME = ".pydanticai-codex-oauth"
STORE_DIR_MODE = 0o700
STORE_FILE_MODE = 0o600
T = TypeVar("T")


def _build_empty_store() -> AuthStore:
    return AuthStore(version=1, profiles={})


def resolve_store_dir(store_dir: Path | None = None) -> Path:
    if store_dir is not None:
        return store_dir.expanduser()

    configured = os.environ.get(STORE_ENV_VAR)
    if configured:
        return Path(configured).expanduser()

    return Path.home() / DEFAULT_STORE_DIRNAME


def get_auth_store_path(store_dir: Path | None = None) -> Path:
    return resolve_store_dir(store_dir) / "auth-store.json"


def get_auth_lock_path(store_dir: Path | None = None) -> Path:
    return resolve_store_dir(store_dir) / "auth-store.lock"


def ensure_store_dir(store_dir: Path | None = None) -> Path:
    resolved = resolve_store_dir(store_dir)
    resolved.mkdir(parents=True, exist_ok=True, mode=STORE_DIR_MODE)
    current_mode = stat.S_IMODE(resolved.stat().st_mode)
    if current_mode != STORE_DIR_MODE:
        resolved.chmod(STORE_DIR_MODE)
    return resolved


def load_store(store_dir: Path | None = None) -> AuthStore:
    store_path = get_auth_store_path(store_dir)
    ensure_store_dir(store_dir)
    if not store_path.exists():
        return _build_empty_store()

    data = json.loads(store_path.read_text(encoding="utf-8"))
    profiles: dict[str, CodexOAuthCredential] = {}
    for profile_id, raw in (data.get("profiles") or {}).items():
        profiles[profile_id] = CodexOAuthCredential(
            type=str(raw["type"]),
            provider=str(raw["provider"]),
            access=str(raw["access"]),
            refresh=str(raw["refresh"]),
            expires=int(raw["expires"]),
            email=raw.get("email"),
            account_id=raw.get("account_id"),
        )
    current_profile_id = data.get("current_profile_id")
    if not isinstance(current_profile_id, str):
        current_profile_id = None

    return AuthStore(version=1, profiles=profiles, current_profile_id=current_profile_id)


def save_store(store: AuthStore, store_dir: Path | None = None) -> None:
    ensure_store_dir(store_dir)
    store_path = get_auth_store_path(store_dir)
    payload = {
        "version": store.version,
        "profiles": {profile_id: asdict(credential) for profile_id, credential in store.profiles.items()},
        "current_profile_id": store.current_profile_id,
    }
    serialized = json.dumps(payload, indent=2) + "\n"
    fd = os.open(store_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, STORE_FILE_MODE)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(serialized)
    store_path.chmod(STORE_FILE_MODE)


def with_store_lock(fn, store_dir: Path | None = None):
    lock_path = get_auth_lock_path(store_dir)
    ensure_store_dir(store_dir)
    while True:
        try:
            handle = lock_path.open("x", encoding="utf-8")
            handle.close()
            break
        except FileExistsError:
            time.sleep(0.15)

    try:
        return fn()
    finally:
        lock_path.unlink(missing_ok=True)


async def with_store_lock_async(fn: Callable[[], Awaitable[T]], store_dir: Path | None = None) -> T:
    lock_path = get_auth_lock_path(store_dir)
    ensure_store_dir(store_dir)
    while True:
        try:
            handle = lock_path.open("x", encoding="utf-8")
            handle.close()
            break
        except FileExistsError:
            await asyncio.sleep(0.15)

    try:
        return await fn()
    finally:
        lock_path.unlink(missing_ok=True)


def get_profile(store: AuthStore, profile_id: str | None = None) -> tuple[str, CodexOAuthCredential] | None:
    preferred = profile_id or store.current_profile_id
    if preferred and preferred in store.profiles:
        return preferred, store.profiles[preferred]

    first = next(iter(store.profiles.items()), None)
    if first is None:
        return None
    return first


def upsert_profile(
    profile_id: str,
    credential: CodexOAuthCredential,
    *,
    set_current: bool = True,
    store_dir: Path | None = None,
) -> None:
    store = load_store(store_dir)
    store.profiles[profile_id] = credential
    if set_current:
        store.current_profile_id = profile_id
    save_store(store, store_dir)
