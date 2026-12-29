"""Guided setup: write .env, test the login once, and connect Claude Code."""

import getpass
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .client import OctopaiClient, OctopaiError
from .config import PROJECT_ROOT, ConfigError, Credentials, check_url, load_credentials


def yes(question: str) -> bool:
    return input(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes")


def ask_credentials() -> Credentials:
    while True:
        address = input("Octopai address (for example https://your-company.octopai.com): ").strip()
        try:
            url = check_url(address if "://" in address else f"https://{address}")
            break
        except ConfigError:
            print("  That is not an Octopai address. It must end in .octopai.com, with nothing after it.")
    username = password = ""
    while not username:
        username = input("Email: ").strip()
    while not password:
        password = getpass.getpass("Password (nothing appears while you type): ")
    return Credentials(username, password, url)


def save(credentials: Credentials, env_file: Path) -> None:
    def quote(value: str) -> str:
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"

    text = (f"OCTOPAI_URL={credentials.url}\nUSERNAME_OCTOPAI={quote(credentials.username)}\n"
            f"PASSWORD_OCTOPAI={quote(credentials.password)}\n")
    # Created readable by this user only (on Windows the folder's permissions apply).
    with open(os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
        file.write(text)
    if os.name == "posix":
        env_file.chmod(0o600)


def server_command() -> list[str]:
    return [shutil.which("uv") or os.environ.get("UV") or "uv", "run", "--directory", str(PROJECT_ROOT), "octopai-mcp"]


def connect_claude_code(command: list[str]) -> None:
    claude = shutil.which("claude")
    if claude and yes("\nAdd Octopai to Claude Code, for all your projects?"):
        run = subprocess.run([claude, "mcp", "add", "--scope", "user", "octopai", "--", *command],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        if run.returncode == 0:
            print("Added. Restart Claude Code to use it.")
        else:
            print(f"Claude Code did not add it: {(run.stderr or run.stdout).strip()}")
    print("\nFor Claude Desktop, Cursor and other MCP clients, add this to their MCP settings file:\n")
    print(json.dumps({"mcpServers": {"octopai": {"command": command[0], "args": command[1:]}}}, indent=2))


def run(env_file: Path) -> int:
    print("Octopai MCP setup\n")
    credentials = None
    if env_file.exists():
        try:
            credentials = load_credentials(env_file)
        except ConfigError:
            print("The current .env is incomplete, so it will be replaced.")
        if credentials and not yes(f"Use the saved settings for {credentials.username}?"):
            credentials = None
    if credentials is None:
        credentials = ask_credentials()
        save(credentials, env_file)
        print("Saved in .env on this computer.")

    print("\nTesting the login...")
    try:
        with OctopaiClient(credentials) as client:
            client.login()  # once only: repeated failures could lock the account
    except OctopaiError as exc:
        print(f"{exc}\n\nSetup is not finished. Run it again to correct your details. Check them first: "
              "several wrong passwords in a row could lock your account.")
        return 1
    print("Login works.")
    connect_claude_code(server_command())
    print('\nDone. Try asking: "Search Octopai for tables with customer in the name."')
    return 0


def main() -> None:
    try:
        sys.exit(run(PROJECT_ROOT / ".env"))
    except (KeyboardInterrupt, EOFError):
        print("\nSetup cancelled.")
        sys.exit(1)
