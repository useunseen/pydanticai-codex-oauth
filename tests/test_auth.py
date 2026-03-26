from __future__ import annotations

import json
from pathlib import Path

from pydanticai_codex_oauth.auth import import_from_file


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
