from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from pydantic_ai import Agent

from .auth import get_current_profile_info, login_from_import, login_with_oauth
from .model import DEFAULT_CODEX_MODEL, DEFAULT_INSTRUCTIONS, CodexOAuthModel
from .store import get_auth_store_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pydanticai-codex-oauth",
        description="Use Codex OAuth credentials through an importable PydanticAI model.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    login_parser = subparsers.add_parser("login", help="Run Codex OAuth or import an existing credential")
    login_parser.add_argument(
        "--from",
        dest="import_from",
        choices=("oauth", "codex-cli", "file"),
        default="oauth",
        help="Login source",
    )
    login_parser.add_argument("--file", type=Path, help="Path to an auth file or auth store")
    login_parser.add_argument("--store-dir", type=Path, help="Override the auth store directory")
    login_parser.add_argument(
        "--remote",
        action="store_true",
        help="Use manual paste-back flow instead of localhost callback for OAuth",
    )

    whoami_parser = subparsers.add_parser("whoami", help="Show the current stored profile")
    whoami_parser.add_argument("--store-dir", type=Path, help="Override the auth store directory")

    prompt_parser = subparsers.add_parser("prompt", help="Send a prompt through PydanticAI to Codex")
    prompt_parser.add_argument("text", help="Prompt text")
    prompt_parser.add_argument("--stream", action="store_true", help="Stream output incrementally")
    prompt_parser.add_argument("--model", default=DEFAULT_CODEX_MODEL, help="Codex model id")
    prompt_parser.add_argument("--store-dir", type=Path, help="Override the auth store directory")
    prompt_parser.add_argument(
        "--system",
        default=DEFAULT_INSTRUCTIONS,
        help="Override the default instructions",
    )
    return parser


def run_login(args: argparse.Namespace) -> None:
    if args.import_from == "oauth":
        result = asyncio.run(login_with_oauth(remote=args.remote, store_dir=args.store_dir))
    else:
        result = login_from_import(args.import_from, file=args.file, store_dir=args.store_dir)
    print(f"Stored profile: {result.profile_id}")
    if result.credential.email:
        print(f"Email: {result.credential.email}")
    if result.credential.account_id:
        print(f"Account ID: {result.credential.account_id}")
    print(f"Expires: {result.credential.expires}")
    print(f"Auth store: {get_auth_store_path(args.store_dir)}")


def run_whoami(args: argparse.Namespace) -> None:
    current = get_current_profile_info(store_dir=args.store_dir)
    if current is None:
        print("No stored profile.")
        return

    print(f"Profile: {current.profile_id}")
    print(f"Provider: {current.credential.provider}")
    if current.credential.email:
        print(f"Email: {current.credential.email}")
    if current.credential.account_id:
        print(f"Account ID: {current.credential.account_id}")
    print(f"Expires: {current.credential.expires}")
    print(f"Auth store: {get_auth_store_path(args.store_dir)}")


async def run_prompt(args: argparse.Namespace) -> None:
    agent = Agent(
        model=CodexOAuthModel(
            model_name=args.model,
            store_dir=args.store_dir,
        ),
        instructions=args.system,
    )
    async with agent.run_stream(args.text) as result:
        rendered = ""
        async for text in result.stream_text():
            delta = text[len(rendered) :]
            if delta and args.stream:
                print(delta, end="", flush=True)
            rendered = text

    if args.stream:
        print()
        return

    print(rendered)


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "login":
        run_login(args)
        return
    if args.command == "whoami":
        run_whoami(args)
        return
    if args.command == "prompt":
        asyncio.run(run_prompt(args))
        return

    parser.error(f"Unknown command: {args.command}")


if __name__ == "__main__":
    main()
