from __future__ import annotations

import asyncio
import json
import socket
import threading
from pathlib import Path

from pydanticai_codex_oauth import auth
from pydanticai_codex_oauth.auth import AuthorizationFlow, CodexOAuthCredential, LocalOAuthServer, import_from_file


def test_import_from_file_reads_snake_case_auth_store(tmp_path: Path) -> None:
    store_path = tmp_path / "auth-store.json"
    store_path.write_text(
        json.dumps(
            {
                "profiles": {
                    "openai-codex:default": {
                        "access": "access-token",
                        "refresh": "refresh-token",
                        "expires": 123,
                        "email": "user@example.com",
                        "account_id": "acct-123",
                    }
                },
                "current_profile_id": "openai-codex:default",
            }
        ),
        encoding="utf-8",
    )

    resolved = import_from_file(store_path)

    assert resolved.profile_id == "openai-codex:default"
    assert resolved.credential.email == "user@example.com"
    assert resolved.credential.account_id == "acct-123"


def test_import_from_file_reads_camel_case_auth_store(tmp_path: Path) -> None:
    store_path = tmp_path / "auth-store.json"
    store_path.write_text(
        json.dumps(
            {
                "profiles": {
                    "openai-codex:default": {
                        "access": "access-token",
                        "refresh": "refresh-token",
                        "expires": 123,
                        "email": "user@example.com",
                        "accountId": "acct-456",
                    }
                },
                "currentProfileId": "openai-codex:default",
            }
        ),
        encoding="utf-8",
    )

    resolved = import_from_file(store_path)

    assert resolved.profile_id == "openai-codex:default"
    assert resolved.credential.account_id == "acct-456"


def test_resolve_listener_addresses_keeps_ipv4_and_ipv6(monkeypatch) -> None:
    captured: list[tuple[str, int]] = []

    def fake_getaddrinfo(host: str, port: int, **kwargs: object):
        captured.append((host, port))
        return [
            (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("::1", port, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", port)),
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", port)),
        ]

    monkeypatch.setattr(auth.socket, "getaddrinfo", fake_getaddrinfo)

    resolved = auth._resolve_listener_addresses("localhost", 1455)

    assert captured == [("localhost", 1455)]
    assert resolved == [
        (socket.AF_INET6, ("::1", 1455, 0, 0)),
        (socket.AF_INET, ("127.0.0.1", 1455)),
    ]


def test_login_with_oauth_starts_server_before_opening_browser(tmp_path: Path, monkeypatch) -> None:
    calls: list[str] = []
    callback_event = threading.Event()
    callback_event.set()

    monkeypatch.setattr(
        auth,
        "_create_authorization_flow",
        lambda originator="pi": AuthorizationFlow(
            verifier="verifier",
            state="state",
            url="https://auth.openai.test/authorize",
        ),
    )

    def fake_start_local_oauth_server(state: str) -> LocalOAuthServer:
        calls.append(f"start:{state}")
        return LocalOAuthServer(
            servers=[],
            event=callback_event,
            code="auth-code",
            threads=[],
        )

    async def fake_exchange_authorization_code(code: str, verifier: str) -> CodexOAuthCredential:
        calls.append(f"exchange:{code}:{verifier}")
        return CodexOAuthCredential(
            type="oauth",
            provider="openai-codex",
            access="access-token",
            refresh="refresh-token",
            expires=123,
            email="user@example.com",
            account_id="acct-123",
        )

    monkeypatch.setattr(auth, "_start_local_oauth_server", fake_start_local_oauth_server)
    monkeypatch.setattr(auth, "_stop_local_oauth_server", lambda oauth_server: calls.append("stop"))
    monkeypatch.setattr(auth, "_exchange_authorization_code", fake_exchange_authorization_code)
    monkeypatch.setattr(auth.webbrowser, "open", lambda url: calls.append(f"open:{url}") or True)

    resolved = asyncio.run(auth.login_with_oauth(remote=False, store_dir=tmp_path))

    assert calls[:3] == [
        "start:state",
        "open:https://auth.openai.test/authorize",
        "exchange:auth-code:verifier",
    ]
    assert calls[-1] == "stop"
    assert resolved.profile_id == "openai-codex:user@example.com"
