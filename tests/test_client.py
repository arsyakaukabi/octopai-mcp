import base64
import json

import httpx
import pytest
import respx

from octopai_tools import client as client_module
from octopai_tools.client import (
    GRAPHQL_QUERIES, NotAllowedError, OctopaiClient, OctopaiError, build_graphql, check_allowed,
)
from octopai_tools.config import ConfigError, Credentials, load_credentials

USER, PASSWORD, TOKEN = "someone@example.com", "p$ss-Word", "token-abc"
BASE_URL = "https://demo.octopai.com"
ASSETS = "/api/v2.0/assets/query"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(client_module.time, "sleep", lambda _: None)


@pytest.fixture
def api():
    with respx.mock(base_url=BASE_URL) as mock:
        mock.post("/api/UserAccount/Login").respond(json={"accessToken": TOKEN, "error": None})
        yield mock


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/UserAccount/DeleteUser"), ("POST", "/api/UserAccount/NewUser"),
    ("POST", "/api/userAccount/makeSignUp"), ("POST", "/api/lineage/UpdateExcluded"),
    ("POST", "/api/Connections/DeleteUsage"), ("POST", "/api/connection/extract"),
    ("POST", "/api/graphql"), ("POST", "/api/clientQueries/getConnections"),
    ("POST", "/api/something/unknown"), ("POST", "/api/userAccount/getUserProfile"), ("DELETE", ASSETS), ("GET", "/api/v2.0/lineage"),
    ("POST", "/api/v2.0/lineage/"), ("POST", "/api/v2.0/lineage\n"),
    ("GET", ASSETS + "/scroll/.."), ("GET", ASSETS + "/scroll/../../../UserAccount/users"),
    ("GET", ASSETS + "/scroll/a?x=1"), ("POST", "https://example.com" + ASSETS),
])
def test_allowlist_rejects(method, path):
    with pytest.raises(NotAllowedError):
        check_allowed(method, path)


def test_blocked_request_never_reaches_the_network():
    with respx.mock(assert_all_called=False) as mock, OctopaiClient(Credentials(USER, PASSWORD, BASE_URL)) as c:
        with pytest.raises(NotAllowedError):
            c.request("POST", "/api/UserAccount/DeleteUser", {})
        for name in ("mutation { x }", "{ oBG { getTools { tOOL_NAME } } } mutation { x }"):
            with pytest.raises(NotAllowedError):
                c.graphql(name)
        assert not mock.calls


def test_graphql_templates_are_single_read_queries():
    for text in GRAPHQL_QUERIES.values():
        assert text.startswith("{") and "utation" not in text and "xport" not in text


def test_graphql_arguments_cannot_break_out_of_the_string():
    attack = '") { x } } } mutation { a \\'
    query = build_graphql("object_details", {"object_id": attack, "user_id": ""})
    assert json.dumps(attack) in query


def test_env_file_wins_over_os_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("USERNAME_OCTOPAI", "from-os")
    env = tmp_path / ".env"
    env.write_text(f"USERNAME_OCTOPAI={USER}\nPASSWORD_OCTOPAI={PASSWORD}\nOCTOPAI_URL={BASE_URL}/\n")
    credentials = load_credentials(env)
    assert (credentials.username, credentials.password) == (USER, PASSWORD)
    assert PASSWORD not in repr(credentials) and USER not in repr(credentials)


def test_empty_env_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("PASSWORD_OCTOPAI", "from-os")
    env = tmp_path / ".env"
    env.write_text("USERNAME_OCTOPAI=a\nPASSWORD_OCTOPAI=\nOCTOPAI_URL=https://demo.octopai.com\n")
    with pytest.raises(ConfigError):
        load_credentials(env)


@pytest.mark.parametrize("status,body", [
    (401, {"error": f"Incorrect username or password for {USER}"}), (200, {"error": "locked", "accessToken": None}), (503, {}),
])
def test_login_is_tried_once_and_hides_credentials(status, body):
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/api/UserAccount/Login").respond(status, json=body)
        with OctopaiClient(Credentials(USER, PASSWORD, BASE_URL)) as c, pytest.raises(OctopaiError) as error:
            c.request("POST", ASSETS, {})
        assert route.call_count == 1
        assert USER not in str(error.value) and PASSWORD not in str(error.value)


def test_retries_stop_after_three_and_errors_hide_the_token(api):
    route = api.post(ASSETS).respond(500, text=f"failed for {TOKEN} {PASSWORD}")
    with OctopaiClient(Credentials(USER, PASSWORD, BASE_URL)) as c, pytest.raises(OctopaiError) as error:
        c.request("POST", ASSETS, {})
    assert route.call_count == 4
    assert TOKEN not in str(error.value) and PASSWORD not in str(error.value)


def test_403_is_not_retried(api):
    route = api.post(ASSETS).respond(403)
    with OctopaiClient(Credentials(USER, PASSWORD, BASE_URL)) as c, pytest.raises(OctopaiError):
        c.request("POST", ASSETS, {})
    assert route.call_count == 1


def test_connections_drop_sensitive_fields(api):
    row = {"CONNECTION_ID": 1, "CONNECTION_NAME": "demo", "MODULE_TYPE": "DB", "MODULE_NAME": "X",
           "CONNECTION_PASSWORD": "hidden-1", "CONNECTION_USER_NAME": "hidden-2", "CONNECTION_VALUE": "hidden-3"}
    api.post("/api/clientQueries/getConnections").mock(
        return_value=httpx.Response(200, json={"res": [json.dumps([row])], "error": None}))
    with OctopaiClient(Credentials(USER, PASSWORD, BASE_URL)) as c:
        result = c.connections()
    assert result[0]["CONNECTION_NAME"] == "demo" and "hidden" not in str(result)


def jwt(name, lifetime):
    part = base64.urlsafe_b64encode(json.dumps({"iat": 1000, "exp": 1000 + lifetime, "n": name}).encode())
    return f"x.{part.decode().rstrip('=')}.y"


def test_token_is_renewed_before_it_expires(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(client_module.time, "monotonic", lambda: clock[0])
    with respx.mock(base_url=BASE_URL) as mock:
        login = mock.post("/api/UserAccount/Login").mock(side_effect=[
            httpx.Response(200, json={"accessToken": jwt(n, 3600)}) for n in (1, 2)])
        route = mock.post(ASSETS).respond(json={})
        with OctopaiClient(Credentials(USER, PASSWORD, BASE_URL)) as c:
            for clock[0], logins in ((0, 1), (3000, 1), (3500, 2)):
                c.request("POST", ASSETS, {})
                assert login.call_count == logins
        assert route.calls.last.request.headers["authorization"] == f"Bearer {jwt(2, 3600)}"


def test_unreadable_token_gets_a_default_lifetime():
    assert client_module.token_lifetime("not-a-jwt") == client_module.DEFAULT_TOKEN_SECONDS


def test_401_renews_once_and_retries_once(api):
    route = api.post(ASSETS).mock(side_effect=[httpx.Response(401), httpx.Response(200, json={"ok": 1})])
    with OctopaiClient(Credentials(USER, PASSWORD, BASE_URL)) as c:
        assert c.request("POST", ASSETS, {}) == {"ok": 1}
        route.mock(return_value=httpx.Response(401))
        with pytest.raises(OctopaiError):
            c.request("POST", ASSETS, {})
    assert route.call_count == 4


def test_rejected_login_is_never_repeated_but_a_server_error_can_be():
    with respx.mock(base_url=BASE_URL) as mock:
        login = mock.post("/api/UserAccount/Login").mock(side_effect=[
            httpx.Response(503), httpx.Response(401, json={"error": "no"}), httpx.Response(200, json={"accessToken": TOKEN})])
        with OctopaiClient(Credentials(USER, PASSWORD, BASE_URL)) as c:
            for _ in range(4):
                with pytest.raises(OctopaiError):
                    c.request("POST", ASSETS, {})
        assert login.call_count == 2


def test_read_timeout_is_not_repeated_and_says_what_to_do(api):
    route = api.post(ASSETS).mock(side_effect=httpx.ReadTimeout("slow"))
    with OctopaiClient(Credentials(USER, PASSWORD, BASE_URL)) as c, pytest.raises(OctopaiError, match="Narrow the search"):
        c.request("POST", ASSETS, {})
    assert route.call_count == 1


@pytest.mark.parametrize("url", [
    "", "http://demo.octopai.com", "https://example.com", "https://octopai.com.example.com",
    "https://evil-octopai.com", "https://demo.octopai.com@example.com", "https://demo.octopai.com/path", "demo.octopai.com",
])
def test_credentials_cannot_be_pointed_at_another_host(tmp_path, url):
    env = tmp_path / ".env"
    env.write_text(f"USERNAME_OCTOPAI=a\nPASSWORD_OCTOPAI=b\nOCTOPAI_URL={url}\n")
    with pytest.raises(ConfigError, match="OCTOPAI_URL"):
        load_credentials(env)


def test_requests_go_to_the_configured_tenant(api):
    api.post(ASSETS).respond(json={"items": []})
    with OctopaiClient(Credentials(USER, PASSWORD, BASE_URL)) as c:
        c.request("POST", ASSETS, {})
    assert {call.request.url.host for call in api.calls} == {"demo.octopai.com"}
    assert {call.request.headers["Company-Host"] for call in api.calls} == {"demo.octopai.com"}
