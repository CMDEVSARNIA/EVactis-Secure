"""docs/api-reference.md must list every API endpoint and helper command."""

import os

import pytest

from evactis_station.helper.protocol import SCHEMAS

DOC = os.path.join(os.path.dirname(__file__), "..", "..", "..", "docs", "api-reference.md")


def doc():
    with open(DOC) as f:
        return f.read()


def test_every_http_endpoint_is_documented():
    pytest.importorskip("fastapi")
    from evactis_station.api.app import create_app

    class Nothing(object):
        def call(self, cmd, **args):
            return {}
    import tempfile
    app = create_app(Nothing(), os.path.join(tempfile.mkdtemp(), "s.db"), start_event_pump=False,
                     launch_token="x" * 32)
    text = doc()
    missing = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/"):
            continue
        for method in sorted(getattr(route, "methods", ()) - {"HEAD"}):
            if "`%s %s`" % (method, path) not in text:
                missing.append("%s %s" % (method, path))
    assert not missing, "add to docs/api-reference.md: " + ", ".join(missing)


def test_every_helper_command_is_documented():
    text = doc()
    missing = [c for c in SCHEMAS if "| `%s` |" % c not in text]
    assert not missing, "add to docs/api-reference.md: " + ", ".join(missing)


def test_no_documented_endpoint_is_stale():
    pytest.importorskip("fastapi")
    import re
    from evactis_station.api.app import create_app

    class Nothing(object):
        def call(self, cmd, **args):
            return {}
    import tempfile
    app = create_app(Nothing(), os.path.join(tempfile.mkdtemp(), "s.db"), start_event_pump=False,
                     launch_token="x" * 32)
    real = {"%s %s" % (m, r.path) for r in app.routes for m in getattr(r, "methods", ()) if r.path.startswith("/api/")}
    documented = set(re.findall(r"`((?:GET|POST) /api/[^`?]*)`", doc()))
    assert not documented - real, "documented but not in the code: %s" % sorted(documented - real)
