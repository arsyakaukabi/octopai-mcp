import pytest


def pytest_addoption(parser):
    parser.addoption("--live", action="store_true", help="run tests against the real Octopai tenant")


def pytest_collection_modifyitems(config, items):
    if not config.getoption("--live"):
        for item in items:
            if "live" in item.keywords:
                item.add_marker(pytest.mark.skip(reason="needs --live"))
