"""Address and credentials, read only from the project's .env file (never from OS variables)."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Credentials:
    username: str = field(repr=False)
    password: str = field(repr=False)
    url: str


def check_url(value: str) -> str:
    """The tenant address. Credentials are sent there, so only HTTPS hosts under octopai.com are accepted."""
    parts = urlsplit(value.strip().rstrip("/"))
    if not re.fullmatch(r"([a-z0-9-]+\.)+octopai\.com", parts.netloc.lower()) or parts.scheme != "https" \
            or parts.path or parts.query or parts.fragment:
        raise ConfigError("OCTOPAI_URL in .env must look like https://your-company.octopai.com.")
    return f"https://{parts.netloc.lower()}"


def load_credentials(env_file: Path | None = None) -> Credentials:
    # dotenv_values ignores os.environ; interpolation is off so "$" in a password is literal.
    values = dotenv_values(env_file or PROJECT_ROOT / ".env", interpolate=False)
    username = values.get("USERNAME_OCTOPAI") or ""
    password = values.get("PASSWORD_OCTOPAI") or ""
    url = values.get("OCTOPAI_URL") or ""
    if not username or not password or not url:
        raise ConfigError("Fill in OCTOPAI_URL, USERNAME_OCTOPAI and PASSWORD_OCTOPAI in .env.")
    return Credentials(username, password, check_url(url))
