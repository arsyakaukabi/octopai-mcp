"""Read-only Octopai HTTP client. Every request must match the allowlist."""

import base64
import json
import re
import threading
import time
from typing import Any

import httpx

from .config import Credentials

LOGIN_PATH = "/api/UserAccount/Login"

# (method, full-path pattern). Anything not listed here is rejected before it is sent.
ALLOWLIST: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("POST", re.compile(r"/api/v2\.0/assets/query")),
    ("GET", re.compile(r"/api/v2\.0/assets/query/scroll/(?!\.+$)[A-Za-z0-9._=-]+")),
    ("POST", re.compile(r"/api/v2\.0/lineage")),
)

# The raw response contains passwords and connection strings, so this path is reachable
# only through OctopaiClient.connections(), which keeps the fields below and drops the rest.
CONNECTIONS_PATH = "/api/clientQueries/getConnections"
CONNECTION_FIELDS = ("CONNECTION_ID", "CONNECTION_NAME", "MODULE_TYPE", "MODULE_NAME")

GRAPHQL_PATH = "/api/graphql"  # reachable only through OctopaiClient.graphql()

# The search scope, in the form the web app sends. Without it the search times out.
KNOWLEDGE_HUB_SCOPE = json.dumps(
    [["TABLEAU", "Physical", "Semantic", "Presentation", "Report"]]
    + [[tool, "Physical"] for tool in ("SQL Server", "IMPALA", "HIVE", "AtScale",
       "Cloudera Machine Learning", "Dataiku", "Informatica", "NIFI")]
)

# Fixed read queries. "$name" marks a string argument, inserted as an escaped literal.
# Callers choose a name and values; they can never supply GraphQL text.
GRAPHQL_QUERIES: dict[str, str] = {
    "introspection": (
        "{ __schema { queryType { name } types { name kind fields { name "
        "args { name type { name kind ofType { name } } } "
        "type { name kind ofType { name } } } } } }"
    ),
    "search_objects": (
        "{ oBG { searchObject(pageNumber: $page, rowsInPage: $rows, searchType: \"NoSS\", "
        "searchContent: $content, toolFiltering: " + KNOWLEDGE_HUB_SCOPE + ", "
        "status: \"0,1,2,3\", rate: \"0,5\", type: $types, suspend: \"false\", "
        "fromCreateDate: \"01-01-1900\", toCreateDate: $today, "
        "fromLastDate: \"01-01-1900\", toLastDate: $today, sortBy: \"Asc\") { "
        "oBJECT_ID oBJECT_NAME oBJECT_TYPE oBJECT_PATH tOOL_TYPE lAYER aBG_STATUS "
        "oBJECT_DESCRIPTION oCT_SHORT_DESCRIPTION } } }"
    ),
    "object_details": (
        "{ oBG { getObjectDetails(oBJECT_ID: $object_id, uSER_ID: $user_id) { "
        "oBJECT_ID oBJECT_NAME oBJECT_TYPE oBJECT_PATH tOOL_TYPE lAYER dATA_TYPE "
        "sOURCE_SYSTEM oWNER dATA_STEWARD sTATUS aBG_STATUS lAST_UPDATEDATE "
        "oBJECT_DESCRIPTION oCT_SHORT_DESCRIPTION oCT_OBJECT_DESCRIPTION "
        "oCT_CALCULATION_DESCRIPTION eXPRESSION } } }"
    ),
}

MIN_INTERVAL_SECONDS = 0.5
MAX_RETRIES = 3
CONNECT_RETRIES = 6
RENEW_BEFORE_SECONDS = 120
DEFAULT_TOKEN_SECONDS = 45 * 60  # used when the token's own lifetime cannot be read


class OctopaiError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class NotAllowedError(OctopaiError):
    pass


def check_allowed(method: str, path: str) -> None:
    if not any(m == method and p.fullmatch(path) for m, p in ALLOWLIST):
        raise NotAllowedError(f"Blocked: {method} {path} is not on the read-only allowlist.")


def build_graphql(name: str, arguments: dict[str, str]) -> str:
    template = GRAPHQL_QUERIES.get(name)
    if template is None:
        raise NotAllowedError(f"Blocked: GraphQL query {name!r} is not on the allowlist.")
    if set(re.findall(r"\$(\w+)", template)) != set(arguments):
        raise ValueError(f"Wrong arguments for GraphQL query {name!r}.")
    return re.sub(r"\$(\w+)", lambda m: json.dumps(str(arguments[m[1]])), template)


def token_lifetime(token: str) -> float:
    """Seconds between a JWT's issue and expiry times. Independent of this computer's clock."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return float(claims["exp"]) - float(claims.get("iat", claims.get("nbf")))
    except (IndexError, KeyError, TypeError, ValueError):
        return DEFAULT_TOKEN_SECONDS


class OctopaiClient:
    """Synchronous client: one request at a time, at most two per second."""

    def __init__(self, credentials: Credentials):
        self._credentials = credentials
        self._token: str | None = None
        self._renew_at = 0.0
        self._login_lock = threading.Lock()
        self._login_rejected: OctopaiError | None = None
        self._lock = threading.Lock()
        self._last_request = 0.0
        self.login_info: dict[str, Any] = {}
        headers = {"Company-Host": credentials.url.removeprefix("https://")}  # the web app always sends this
        # Transport retries cover only connections that never opened, so no request
        # (and no login attempt) is ever sent twice by them.
        transport = httpx.HTTPTransport(
            retries=CONNECT_RETRIES, limits=httpx.Limits(keepalive_expiry=60)
        )
        self._http = httpx.Client(
            base_url=credentials.url,
            timeout=httpx.Timeout(50, connect=2.5),
            follow_redirects=False,
            headers=headers,
            transport=transport,
        )

    def __enter__(self) -> "OctopaiClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self._http.close()

    def _redact(self, text: str) -> str:
        secrets = (self._credentials.password, self._credentials.username, self._token)
        for secret in secrets:
            if secret:
                text = text.replace(secret, "[REDACTED]")
        return text

    def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        with self._lock:
            wait = MIN_INTERVAL_SECONDS - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            try:
                return self._http.request(method, path, **kwargs)
            except httpx.ReadTimeout:
                raise OctopaiError(
                    f"Octopai did not answer in time on {path}. Narrow the search (tool, schema, table) or lower depth."
                ) from None
            except httpx.HTTPError as exc:
                raise OctopaiError(
                    self._redact(f"Network error on {path}: {type(exc).__name__}: {exc}")
                ) from None
            finally:
                self._last_request = time.monotonic()

    def login(self) -> None:
        """Log in once. After a rejection this client never tries again, to avoid locking the account."""
        if self._login_rejected:
            raise self._login_rejected
        response = self._send(
            "POST",
            LOGIN_PATH,
            json={
                "Username": self._credentials.username,  # as sent by the web app
                "Password": self._credentials.password,
            },
        )
        try:
            body = response.json()
        except ValueError:
            body = None
        error = body.get("error") if isinstance(body, dict) else None
        token = body.get("accessToken") if isinstance(body, dict) else None
        if response.status_code != 200 or error or not token:
            detail = error or f"{response.headers.get('content-type')}, {len(response.content)} bytes"
            message = f"Login failed: HTTP {response.status_code}, error: {detail}."
            if response.status_code >= 500:  # a server problem, not a rejection
                raise OctopaiError(self._redact(message), response.status_code)
            message += " Check .env, then restart the server. It will not try again by itself."
            self._login_rejected = OctopaiError(self._redact(message), response.status_code)
            raise self._login_rejected
        self._token = token
        lifetime = token_lifetime(token)
        self._renew_at = time.monotonic() + max(lifetime - RENEW_BEFORE_SECONDS, lifetime / 2)
        self.login_info = {
            "fields": sorted(body),
            "expiration": body.get("expiration"),
            "has_refresh_token": bool(body.get("refreshToken")),
            "is_admin": body.get("isAdmin"),
            "auth_level": body.get("authLevel"),
        }

    def request(self, method: str, path: str, body: Any = None) -> Any:
        check_allowed(method, path)
        return self._authorized(method, path, body)

    def connections(self) -> list[dict[str, Any]]:
        body = self._authorized("POST", CONNECTIONS_PATH, None)
        try:
            rows = json.loads(body["res"][0])
            return [{field: row.get(field) for field in CONNECTION_FIELDS} for row in rows]
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise OctopaiError("Unexpected connections response format.") from None

    def graphql(self, name: str, **arguments: str) -> dict[str, Any]:
        query = build_graphql(name, arguments)
        body = self._authorized(
            "POST", GRAPHQL_PATH, {"operationName": None, "query": query, "variables": None}
        )
        if body.get("errors"):
            raise OctopaiError(self._redact(f"GraphQL {name} failed: {str(body['errors'])[:300]}"))
        return body.get("data") or {}

    def _valid_token(self, rejected: str | None = None) -> str:
        """The current token, renewed when it is missing, about to expire, or was just rejected."""
        with self._login_lock:
            if self._token in (None, rejected) or time.monotonic() >= self._renew_at:
                self.login()
            return self._token or ""

    def _authorized(self, method: str, path: str, body: Any) -> Any:
        token, renewed = self._valid_token(), False
        attempt = 0
        while True:
            response = self._send(method, path, json=body, headers={"Authorization": f"Bearer {token}"})
            status = response.status_code
            if status == 401 and not renewed:
                token, renewed = self._valid_token(rejected=token), True
                continue
            if (status == 429 or status >= 500) and attempt < MAX_RETRIES:
                time.sleep(2**attempt)
                attempt += 1
                continue
            break
        if status == 403:
            raise OctopaiError(f"Octopai denied access to {path} (HTTP 403). Do not retry; tell the user.", status)
        if status != 200:
            raise OctopaiError(
                self._redact(f"HTTP {status} on {path}: {response.text[:300]}"), status
            )
        try:
            return response.json()
        except ValueError:
            raise OctopaiError(f"Non-JSON response on {path}", status) from None
