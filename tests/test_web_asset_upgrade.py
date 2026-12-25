"""A reload across an app restart must fetch a single asset generation."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin

from fastapi.testclient import TestClient

import gui
import server_app
from _v1_support import FakeApi, desktop_config, make_remote_app


def _app(tmp_path, monkeypatch, web):
    monkeypatch.setattr(gui, "resource_dir", lambda: web)
    return server_app.create_app(
        desktop_config(tmp_path), engine=object(), api=FakeApi(), token="desk-token",
    )


def _prefix(html):
    return re.search(r"/_tvd-assets/[0-9a-f]{24}/", html)[0]


def test_asset_upgrade_versions_module_graph_and_revalidates_document(tmp_path, monkeypatch):
    web = tmp_path / "web"
    (web / "js").mkdir(parents=True)
    (web / "css").mkdir()
    for name in ("index.html", "setup.html", "taskedit.html"):
        (web / name).write_text(
            '<link href="css/shell.css" rel="stylesheet">'
            '<script type="module" src="/js/main.js"></script>'
            '<script type="module">import("./js/main.js");</script>',
            encoding="utf-8",
        )
    (web / "js" / "main.js").write_text('import "./child.js";', encoding="utf-8")
    module = web / "js" / "child.js"
    module.write_text("export const build = 'old';", encoding="utf-8")
    (web / "css" / "shell.css").write_text("body { color: red; }", encoding="utf-8")

    # Prime exactly those stable URLs a browser would know from v3.0.0.
    with TestClient(_app(tmp_path, monkeypatch, web)) as client:
        assert client.get("/js/child.js").text == "export const build = 'old';"
        html_old = client.get("/")
        prefix_old = _prefix(html_old.text)
        assert client.get(prefix_old + "js/child.js").text == "export const build = 'old';"

    # Same site/storage, replace only one deeply imported module on upgrade.
    module.write_text("export const build = 'new';", encoding="utf-8")
    with TestClient(_app(tmp_path, monkeypatch, web)) as client:
        html_new = client.get("/", headers={"If-None-Match": '"old-document"'})
        prefix = _prefix(html_new.text)
        assert html_new.status_code == 200
        assert prefix != prefix_old
        for path in ("/", "/index.html", "/setup.html", "/taskedit.html?id=one"):
            doc = client.get(path)
            assert doc.headers["Cache-Control"] == "no-store"
            assert f'src="{prefix}js/main.js"' in doc.text
            assert f'import("{prefix}js/main.js")' in doc.text
            assert f'href="{prefix}css/shell.css"' in doc.text
        assert client.get(prefix_old + "js/child.js").status_code == 404
        assert client.get(prefix + "index.html").status_code == 404

        entry = client.get(prefix + "js/main.js")
        assert entry.text == 'import "./child.js";'
        child_url = urljoin(str(entry.url), "./child.js")
        assert child_url.endswith(prefix + "js/child.js")
        child = client.get(child_url)
        assert child.text == "export const build = 'new';"
        assert child.headers["Cache-Control"] == "public, max-age=31536000, immutable"
        conditional = client.get(child_url, headers={"If-None-Match": child.headers["ETag"]})
        assert conditional.status_code == 304
        assert conditional.headers["Cache-Control"] == child.headers["Cache-Control"]
        assert client.get("/js/child.js").headers["Cache-Control"] == "no-cache"


def test_login_setup_documents_revalidate_without_changing_auth(tmp_path, monkeypatch):
    app, auth = make_remote_app(tmp_path, monkeypatch)
    web = Path(gui.resource_dir())
    (web / "setup.html").write_text('<script src="/js/app.js"></script>', encoding="utf-8")
    with TestClient(app, follow_redirects=False) as client:
        redirect = client.get("/")
        assert redirect.status_code == 303
        assert redirect.headers["location"] == "/setup"
        assert redirect.headers["Cache-Control"] == "no-store"
        setup = client.get("/setup")
        assert setup.status_code == 200
        assert setup.headers["Cache-Control"] == "no-store"
        assert _prefix(setup.text) + "js/app.js" in setup.text
        assert auth.setup(auth.bootstrap_token(), "valid-long-password").ok
        redirect = client.get("/")
        assert redirect.headers["location"] == "/login"
        login = client.get("/login")
        assert login.status_code == 200
        assert login.headers["Cache-Control"] == "no-store"
        assert login.text == setup.text
