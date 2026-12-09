"""The interface must never name its data source or call itself a demo.

Checks everything a user can see, in both DATA_SOURCE modes: page text, titles, tooltips, form
placeholders, option labels, string literals in Alpine expressions and inline scripts (toasts,
labels), static JS, the JSON that feeds the client-rendered pages, and message strings in the
Python source. Comments, attribute names, CSS classes, URL paths and log lines are not user-visible
and are ignored.
"""
import ast
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient

import app.db as dbmod
from app.config import get_settings
from app.main import create_app

ROOT = Path(__file__).resolve().parent.parent
BANNED = re.compile(r"\b(demo|fake|mock|sample|test|dummy|placeholder|preview|seed)(s|ed|ing)?\b", re.I)
VISIBLE_ATTRS = {"placeholder", "title", "alt", "aria-label", "aria-description", "label", "value"}
LITERAL = re.compile(r"""'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"|`((?:[^`\\]|\\.)*)`""")
LOGIN = {"email": "a@b.c", "password": "x"}
PAGES = ["/", "/appointments", "/schedule", "/doctors", "/branches", "/leaves", "/patients"]


def user_literals(js: str):
    """String literals in JS/Alpine code that could be shown to a user (not URL paths or CSS classes)."""
    for m in LITERAL.finditer(js):
        s = next(g for g in m.groups() if g is not None)
        if s.startswith(("/", "#", ".", "http")) or re.fullmatch(r"[\w:/.\-\[\]%!]+", s) and "-" in s:
            continue  # URL path, selector or CSS class, not text
        yield s


class Visible(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[str, str]] = []
        self._in: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._in.append(tag)
        for k, v in attrs:
            if not v:
                continue
            if k in VISIBLE_ATTRS and not (tag == "input" and k == "value" and "hidden" in dict(attrs).get("type", "")):
                self.found.append((f"<{tag} {k}>", v))
            elif k.startswith(("x-", ":", "@")):
                self.found += [(f"<{tag} {k}>", s) for s in user_literals(v)]

    def handle_endtag(self, tag):
        if self._in and self._in[-1] == tag:
            self._in.pop()

    def handle_data(self, data):
        if not data.strip():
            return
        if self._in and self._in[-1] == "script":
            self.found += [("<script>", s) for s in user_literals(data)]
        elif not self._in:
            self.found.append(("text", data.strip()))


def audit_html(html: str) -> list[str]:
    p = Visible()
    p.feed(html)
    return [f"{where}: {text!r}" for where, text in p.found if BANNED.search(text)]


def strings_in(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from strings_in(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from strings_in(v)


@pytest.fixture(scope="module", params=["live", "sample"])
def client(request):
    """The same pages, once per data source."""
    mp = pytest.MonkeyPatch()
    get_settings.cache_clear()
    if request.param == "sample":
        mp.setenv("DATA_SOURCE", "sample")
        get_settings.cache_clear()
        app = create_app()
    else:
        import asyncio

        import app.sample_data as sd
        db = AsyncMongoMockClient(tz_aware=True)["live"]
        ds = sd.build_for_today(get_settings().tz)

        async def load():
            for name, rows in ds.as_collections().items():
                await db[name].insert_many(rows)
        asyncio.get_event_loop_policy().new_event_loop().run_until_complete(load())
        app = create_app(db_factory=lambda: db)
    with TestClient(app, follow_redirects=False) as c:
        yield c
    mp.undo()
    get_settings.cache_clear()


def login(c):
    c.cookies.clear()
    assert c.post("/login", data=LOGIN).status_code == 303


def test_login_and_error_pages_use_neutral_wording(client):
    client.cookies.clear()
    pages = {"login": client.get("/login").text,
             "bad login": client.post("/login", data={"email": "a@b.c", "password": "nope"}).text,
             "404": client.get("/no-such-page", headers={"accept": "text/html"}).text}
    for name, html in pages.items():
        assert not audit_html(html), (name, audit_html(html))


def test_every_dashboard_page_uses_neutral_wording(client):
    login(client)
    doctor = client.get("/doctors").text
    assert "Dr. Jamal Ahmed" in doctor
    import re as _re
    jamal = _re.search(r'/schedule\?doctor_id=([0-9a-f]{24})', client.get("/schedule").text)
    urls = PAGES + ([f"/schedule?doctor_id={jamal.group(1)}"] if jamal else [])
    for url in urls:
        r = client.get(url)
        assert r.status_code == 200, url
        assert not audit_html(r.text), (url, audit_html(r.text))


def test_client_rendered_data_and_static_js_use_neutral_wording(client):
    login(client)
    from datetime import datetime, timedelta, timezone
    today = datetime.now(timezone.utc).astimezone(get_settings().tz).date()
    rng = f"start={today - timedelta(days=70)}&end={today + timedelta(days=30)}"
    payloads = {"overview": client.get("/overview/data").json(),
                "appointments": client.get(f"/appointments/data?{rng}").json()}
    ids = sorted(set(re.findall(r"[0-9a-f]{24}", client.get("/patients").text)))
    assert len(ids) >= 60, "the patients page should carry every patient id for the detail panel"
    for i, pid in enumerate(ids):   # every patient's detail, including their notes
        payloads[f"patient {i}"] = client.get(f"/patients/{pid}").json()
    for name, data in payloads.items():
        bad = [t for t in strings_in(data) if BANNED.search(t)]
        assert not bad, (name, bad[:3])
    js = client.get("/static/app.js").text
    assert not [s for s in user_literals(js) if BANNED.search(s)]


def test_message_strings_in_python_source_use_neutral_wording():
    """Error and toast messages come from services, routers, validation and models."""
    allowed = {"sample", "DATA_SOURCE=sample, in-memory"}   # config value and a server-log line, never shown in the UI
    files = [*(ROOT / "app" / "services").glob("*.py"), *(ROOT / "app" / "routers").glob("*.py"),
             *(ROOT / "app" / "models").glob("*.py"), ROOT / "app" / "validation.py", ROOT / "app" / "security.py",
             ROOT / "app" / "templating.py", ROOT / "app" / "main.py"]
    bad = []
    for f in files:
        tree = ast.parse(f.read_text())
        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                      and n.body and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant)}
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings:
                if n.value in allowed or n.value.startswith("/") or "uvicorn" in n.value:
                    continue
                if BANNED.search(n.value):
                    bad.append((f.name, n.lineno, n.value[:60]))
    assert not bad, bad


def test_documents_carry_no_data_source_marker(client):
    """No is_demo-style flag in documents, and nothing in the HTML or JSON that names the source."""
    login(client)
    html = "".join(client.get(u).text for u in PAGES)
    assert not re.search(r"is_(demo|sample|fake|test)|data[_-]?source", html, re.I)
    docs = client.get("/overview/data").text
    assert not re.search(r"is_(demo|sample|fake|test)|data[_-]?source", docs, re.I)
