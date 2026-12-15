from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import mount_dashboard


def make_client(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app shell</html>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    app = FastAPI()
    mount_dashboard(app, tmp_path)
    return TestClient(app)


def test_deep_link_returns_the_app_shell(tmp_path):
    client = make_client(tmp_path)
    for path in ("/dashboard/keys", "/dashboard/requests/nested"):
        r = client.get(path)
        assert r.status_code == 200
        assert "app shell" in r.text


def test_real_files_are_served_as_they_are(tmp_path):
    r = make_client(tmp_path).get("/dashboard/assets/app.js")
    assert r.status_code == 200
    assert r.text == "console.log(1)"


def test_nothing_is_mounted_without_a_build(tmp_path):
    app = FastAPI()
    mount_dashboard(app, tmp_path / "missing")
    assert TestClient(app).get("/dashboard/keys").status_code == 404
