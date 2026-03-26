from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import secrets
import socket
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from .store import (
    CodexOAuthCredential,
    get_profile,
    load_store,
    save_store,
    upsert_profile,
    with_store_lock_async,
)

CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
AUTHORIZE_URL = "https://auth.openai.com/oauth/authorize"
TOKEN_URL = "https://auth.openai.com/oauth/token"
JWT_AUTH_CLAIM_PATH = "https://api.openai.com/auth"
JWT_PROFILE_CLAIM_PATH = "https://api.openai.com/profile"
CODEX_CLI_AUTH_FILENAME = "auth.json"
REDIRECT_URI = "http://localhost:1455/auth/callback"
SCOPE = "openid profile email offline_access"
CALLBACK_TIMEOUT_SECONDS = 120


@dataclass
class ResolvedAuth:
    profile_id: str
    credential: CodexOAuthCredential


@dataclass
class AuthorizationFlow:
    verifier: str
    state: str
    url: str


@dataclass
class LocalOAuthServer:
    servers: list[http.server.ThreadingHTTPServer]
    event: threading.Event
    code: str | None = None
    error: str | None = None
    threads: list[threading.Thread] | None = None


def _decode_jwt_payload(access_token: str) -> dict[str, Any] | None:
    parts = access_token.split(".")
    if len(parts) != 3:
        return None
    try:
        decoded = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)).decode("utf-8")
        payload = json.loads(decoded)
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def _base64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _generate_pkce() -> tuple[str, str]:
    verifier = _base64url_encode(secrets.token_bytes(32))
    challenge = _base64url_encode(hashlib.sha256(verifier.encode("utf-8")).digest())
    return verifier, challenge


def _create_state() -> str:
    return secrets.token_hex(16)


def _create_authorization_flow(originator: str = "pi") -> AuthorizationFlow:
    verifier, challenge = _generate_pkce()
    state = _create_state()
    query = urlencode(
        {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPE,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "id_token_add_organizations": "true",
            "codex_cli_simplified_flow": "true",
            "originator": originator,
        }
    )
    return AuthorizationFlow(verifier=verifier, state=state, url=f"{AUTHORIZE_URL}?{query}")


def _parse_authorization_input(value: str) -> tuple[str | None, str | None]:
    trimmed = value.strip()
    if not trimmed:
        return None, None

    try:
        parsed_url = urlparse(trimmed)
    except ValueError:
        parsed_url = None

    if parsed_url and (parsed_url.scheme or parsed_url.netloc):
        params = parse_qs(parsed_url.query)
        code = params.get("code", [None])[0]
        state = params.get("state", [None])[0]
        return _normalize_non_empty_string(code), _normalize_non_empty_string(state)

    if "#" in trimmed:
        code, state = trimmed.split("#", 1)
        return _normalize_non_empty_string(code), _normalize_non_empty_string(state)

    if "code=" in trimmed:
        params = parse_qs(trimmed)
        code = params.get("code", [None])[0]
        state = params.get("state", [None])[0]
        return _normalize_non_empty_string(code), _normalize_non_empty_string(state)

    return trimmed, None


def _oauth_success_html(message: str) -> bytes:
    return (
        "<!doctype html><html><body style='font-family:sans-serif;padding:2rem'>"
        f"<h1>Authorization Complete</h1><p>{message}</p>"
        "</body></html>"
    ).encode("utf-8")


def _oauth_error_html(message: str) -> bytes:
    return (
        "<!doctype html><html><body style='font-family:sans-serif;padding:2rem'>"
        f"<h1>Authorization Failed</h1><p>{message}</p>"
        "</body></html>"
    ).encode("utf-8")


def _get_redirect_listener_target() -> tuple[str, int, str]:
    parsed = urlparse(REDIRECT_URI)
    host = parsed.hostname
    if not host:
        raise ValueError(f"Redirect URI is missing a host: {REDIRECT_URI}")
    if parsed.port is not None:
        port = parsed.port
    elif parsed.scheme == "https":
        port = 443
    else:
        port = 80
    path = parsed.path or "/"
    return host, port, path


def _resolve_listener_addresses(
    host: str, port: int
) -> list[tuple[int, tuple[str, int] | tuple[str, int, int, int]]]:
    try:
        resolved = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return []

    addresses: list[tuple[int, tuple[str, int] | tuple[str, int, int, int]]] = []
    seen: set[tuple[int, tuple[str, int] | tuple[str, int, int, int]]] = set()
    for family, _, _, _, sockaddr in resolved:
        candidate = (family, sockaddr)
        if candidate in seen:
            continue
        seen.add(candidate)
        addresses.append(candidate)
    return addresses


def _start_local_oauth_server(state: str) -> LocalOAuthServer | None:
    bind_host, bind_port, callback_path = _get_redirect_listener_target()
    oauth_server = LocalOAuthServer(
        servers=[],
        event=threading.Event(),
        threads=[],
    )

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != callback_path:
                self.send_response(404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(_oauth_error_html("Callback route not found."))
                return

            params = parse_qs(parsed.query)
            callback_state = _normalize_non_empty_string(params.get("state", [None])[0])
            callback_code = _normalize_non_empty_string(params.get("code", [None])[0])

            if callback_state != state:
                oauth_server.error = "State mismatch."
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(_oauth_error_html("Invalid state - potential CSRF attack"))
                oauth_server.event.set()
                return

            if not callback_code:
                oauth_server.error = "Missing authorization code."
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(_oauth_error_html("Missing authorization code."))
                oauth_server.event.set()
                return

            oauth_server.code = callback_code
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(_oauth_success_html("OpenAI authentication completed. You can close this window."))
            oauth_server.event.set()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A003
            return

    for family, sockaddr in _resolve_listener_addresses(bind_host, bind_port):
        server_class = type(
            f"OAuthCallbackServer_{family}",
            (http.server.ThreadingHTTPServer,),
            {"address_family": family},
        )
        try:
            server = server_class(sockaddr, Handler)
        except OSError:
            continue
        oauth_server.servers.append(server)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        oauth_server.threads.append(thread)

    if not oauth_server.servers:
        return None
    return oauth_server


def _stop_local_oauth_server(oauth_server: LocalOAuthServer | None) -> None:
    if oauth_server is None:
        return
    for server in oauth_server.servers:
        server.shutdown()
        server.server_close()
    if oauth_server.threads is not None:
        for thread in oauth_server.threads:
            thread.join(timeout=1)


def _prompt_non_empty(message: str) -> str:
    value = input(f"{message}\n> ").strip()
    if not value:
        raise ValueError("Required input was empty.")
    return value


async def _exchange_authorization_code(code: str, verifier: str) -> CodexOAuthCredential:
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(
            TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data={
                "grant_type": "authorization_code",
                "client_id": CLIENT_ID,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": REDIRECT_URI,
            },
        )
    response.raise_for_status()
    data = response.json()

    access = _normalize_non_empty_string(data.get("access_token"))
    refresh = _normalize_non_empty_string(data.get("refresh_token"))
    expires_in = data.get("expires_in")
    if not access or not refresh or not isinstance(expires_in, (int, float)):
        raise ValueError("Codex token exchange response was missing required fields")

    account_id = _extract_account_id(access)
    if not account_id:
        raise ValueError("Failed to extract accountId from token")

    expires = int(time.time() * 1000) + int(expires_in * 1000)
    return _to_credential(access, refresh, expires, account_id=account_id)


async def login_with_oauth(*, remote: bool = False, store_dir: Path | None = None) -> ResolvedAuth:
    flow = _create_authorization_flow()

    if remote:
        print("")
        print("Open this URL in your local browser:")
        print(flow.url)
        print("")
        manual_input = _prompt_non_empty("Paste the authorization code or full redirect URL:")
        code, input_state = _parse_authorization_input(manual_input)
        if input_state and input_state != flow.state:
            raise ValueError("State mismatch.")
        if not code:
            raise ValueError("Missing authorization code.")
        credential = await _exchange_authorization_code(code, flow.verifier)
    else:
        oauth_server = _start_local_oauth_server(flow.state)
        try:
            if oauth_server is None:
                print(f"Unable to start local callback listener on {REDIRECT_URI}. Falling back to manual paste mode.")
                manual_input = _prompt_non_empty("Paste the authorization code or full redirect URL:")
                code, input_state = _parse_authorization_input(manual_input)
                if input_state and input_state != flow.state:
                    raise ValueError("State mismatch.")
                if not code:
                    raise ValueError("Missing authorization code.")
                credential = await _exchange_authorization_code(code, flow.verifier)
            else:
                print(f"Opening browser: {flow.url}")
                webbrowser.open(flow.url)
                print(f"Waiting for callback on {REDIRECT_URI} ...")
                completed = oauth_server.event.wait(timeout=CALLBACK_TIMEOUT_SECONDS)
                if not completed:
                    print("Callback did not complete in time. Falling back to manual paste mode.")
                    manual_input = _prompt_non_empty("Paste the authorization code or full redirect URL:")
                    code, input_state = _parse_authorization_input(manual_input)
                    if input_state and input_state != flow.state:
                        raise ValueError("State mismatch.")
                    if not code:
                        raise ValueError("Missing authorization code.")
                    credential = await _exchange_authorization_code(code, flow.verifier)
                else:
                    if oauth_server.error:
                        raise ValueError(oauth_server.error)
                    if not oauth_server.code:
                        raise ValueError("Missing authorization code.")
                    credential = await _exchange_authorization_code(oauth_server.code, flow.verifier)
        finally:
            _stop_local_oauth_server(oauth_server)

    profile_id = _resolve_profile_id(credential.access, credential.email)
    upsert_profile(profile_id, credential, set_current=True, store_dir=store_dir)
    return ResolvedAuth(profile_id=profile_id, credential=credential)


def _normalize_non_empty_string(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    trimmed = value.strip()
    return trimmed or None


def _extract_email(access_token: str) -> str | None:
    payload = _decode_jwt_payload(access_token)
    profile = payload.get(JWT_PROFILE_CLAIM_PATH) if payload else None
    if not isinstance(profile, dict):
        return None
    return _normalize_non_empty_string(profile.get("email"))


def _extract_account_id(access_token: str) -> str | None:
    payload = _decode_jwt_payload(access_token)
    auth = payload.get(JWT_AUTH_CLAIM_PATH) if payload else None
    if not isinstance(auth, dict):
        return None
    return _normalize_non_empty_string(auth.get("chatgpt_account_id"))


def _extract_stable_subject(access_token: str) -> str | None:
    payload = _decode_jwt_payload(access_token)
    if payload is None:
        return None

    auth = payload.get(JWT_AUTH_CLAIM_PATH)
    if isinstance(auth, dict):
        for key in ("chatgpt_account_user_id", "chatgpt_user_id", "user_id", "chatgpt_account_id"):
            value = _normalize_non_empty_string(auth.get(key))
            if value:
                return value

    return _normalize_non_empty_string(payload.get("sub"))


def _decode_jwt_expiry_ms(access_token: str) -> int | None:
    payload = _decode_jwt_payload(access_token)
    if payload is None:
        return None
    exp = payload.get("exp")
    if isinstance(exp, (int, float)) and exp > 0:
        return int(exp * 1000)
    return None


def _resolve_profile_id(access_token: str, fallback_email: str | None = None) -> str:
    email = _extract_email(access_token) or fallback_email
    if email:
        return f"openai-codex:{email}"

    stable_subject = _extract_stable_subject(access_token)
    if stable_subject:
        encoded = base64.urlsafe_b64encode(stable_subject.encode("utf-8")).decode("ascii").rstrip("=")
        return f"openai-codex:id-{encoded}"

    return "openai-codex:default"


def _to_credential(
    access: str,
    refresh: str,
    expires: int,
    *,
    email: str | None = None,
    account_id: str | None = None,
) -> CodexOAuthCredential:
    return CodexOAuthCredential(
        type="oauth",
        provider="openai-codex",
        access=access,
        refresh=refresh,
        expires=expires,
        email=_extract_email(access) or email,
        account_id=_extract_account_id(access) or account_id,
    )


def _resolve_codex_home() -> Path:
    configured = os.environ.get("CODEX_HOME")
    home = Path(configured).expanduser() if configured else Path("~/.codex").expanduser()
    try:
        return home.resolve()
    except FileNotFoundError:
        return home


def _import_from_codex_cli_path(auth_path: Path) -> ResolvedAuth:
    if not auth_path.exists():
        raise FileNotFoundError(f"Codex CLI auth file not found: {auth_path}")

    data = json.loads(auth_path.read_text(encoding="utf-8"))
    tokens = data.get("tokens")
    if not isinstance(tokens, dict):
        raise ValueError(f"Invalid Codex CLI auth file: {auth_path}")

    access = _normalize_non_empty_string(tokens.get("access_token"))
    refresh = _normalize_non_empty_string(tokens.get("refresh_token"))
    if not access or not refresh:
        raise ValueError(f"Codex CLI auth file is missing access or refresh token: {auth_path}")

    fallback_expiry = int(auth_path.stat().st_mtime * 1000) + 60 * 60 * 1000
    expires = _decode_jwt_expiry_ms(access) or fallback_expiry
    account_id = _normalize_non_empty_string(tokens.get("account_id"))
    credential = _to_credential(access, refresh, expires, account_id=account_id)
    profile_id = _resolve_profile_id(access, credential.email)
    return ResolvedAuth(profile_id=profile_id, credential=credential)


def import_from_codex_cli() -> ResolvedAuth:
    return _import_from_codex_cli_path(_resolve_codex_home() / CODEX_CLI_AUTH_FILENAME)


def import_from_auth_store(store_path: Path) -> ResolvedAuth:
    if not store_path.exists():
        raise FileNotFoundError(f"Auth store not found: {store_path}")

    data = json.loads(store_path.read_text(encoding="utf-8"))
    profiles = data.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError(f"Auth store has no profiles: {store_path}")

    current_profile_id = data.get("current_profile_id")
    if not isinstance(current_profile_id, str):
        current_profile_id = data.get("currentProfileId")
    raw = profiles.get(current_profile_id) if isinstance(current_profile_id, str) else None
    if raw is None:
        current_profile_id, raw = next(iter(profiles.items()))

    access = _normalize_non_empty_string(raw.get("access") if isinstance(raw, dict) else None)
    refresh = _normalize_non_empty_string(raw.get("refresh") if isinstance(raw, dict) else None)
    expires_raw = raw.get("expires") if isinstance(raw, dict) else None
    if not access or not refresh or not isinstance(expires_raw, (int, float)):
        raise ValueError(f"Auth store is missing required fields: {store_path}")

    credential = _to_credential(
        access,
        refresh,
        int(expires_raw),
        email=_normalize_non_empty_string(raw.get("email") if isinstance(raw, dict) else None),
        account_id=_normalize_non_empty_string(
            (raw.get("account_id") or raw.get("accountId")) if isinstance(raw, dict) else None
        ),
    )
    profile_id = current_profile_id if isinstance(current_profile_id, str) else _resolve_profile_id(access, credential.email)
    return ResolvedAuth(profile_id=profile_id, credential=credential)


def import_from_file(path: Path) -> ResolvedAuth:
    lowered = path.name.lower()
    if lowered == CODEX_CLI_AUTH_FILENAME:
        return _import_from_codex_cli_path(path)
    return import_from_auth_store(path)


def login_from_import(
    import_from: Literal["codex-cli", "file"] = "codex-cli",
    *,
    file: Path | None = None,
    store_dir: Path | None = None,
) -> ResolvedAuth:
    if import_from == "codex-cli":
        resolved = import_from_codex_cli()
    else:
        if file is None:
            raise ValueError("--file is required when --from file is used")
        resolved = import_from_file(file)

    upsert_profile(resolved.profile_id, resolved.credential, set_current=True, store_dir=store_dir)
    return resolved


async def refresh_credential(credential: CodexOAuthCredential) -> CodexOAuthCredential:
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(
            TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data={
                "grant_type": "refresh_token",
                "refresh_token": credential.refresh,
                "client_id": CLIENT_ID,
            },
        )
    response.raise_for_status()
    data = response.json()

    access = _normalize_non_empty_string(data.get("access_token"))
    refresh = _normalize_non_empty_string(data.get("refresh_token")) or credential.refresh
    expires_in = data.get("expires_in")
    if not access or not refresh or not isinstance(expires_in, (int, float)):
        raise ValueError("Codex token refresh response was missing required fields")

    expires = int(time.time() * 1000) + int(expires_in * 1000)
    return _to_credential(access, refresh, expires, email=credential.email, account_id=credential.account_id)


async def resolve_access_token(*, profile_id: str | None = None, store_dir: Path | None = None) -> ResolvedAuth:
    async def _resolve() -> ResolvedAuth:
        store = load_store(store_dir)
        current = get_profile(store, profile_id)
        if current is None:
            raise RuntimeError("No stored Codex OAuth profile. Run `login` first.")

        resolved_profile_id, credential = current
        if credential.expires > int(time.time() * 1000):
            return ResolvedAuth(profile_id=resolved_profile_id, credential=credential)

        next_credential = await refresh_credential(credential)
        store.profiles[resolved_profile_id] = next_credential
        store.current_profile_id = resolved_profile_id
        save_store(store, store_dir)
        return ResolvedAuth(profile_id=resolved_profile_id, credential=next_credential)

    return await with_store_lock_async(_resolve, store_dir)


def get_current_profile_info(*, profile_id: str | None = None, store_dir: Path | None = None) -> ResolvedAuth | None:
    store = load_store(store_dir)
    current = get_profile(store, profile_id)
    if current is None:
        return None
    resolved_profile_id, credential = current
    return ResolvedAuth(profile_id=resolved_profile_id, credential=credential)
