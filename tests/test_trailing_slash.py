"""A trailing slash in an API address must not lose a save (POST answered with 307)."""

from fastapi.testclient import TestClient

from src.api.main import create_app


def test_post_with_trailing_slash_reaches_the_route():
    client = TestClient(create_app())
    with_slash = client.post("/api/projects/", data={}, follow_redirects=False)
    without = client.post("/api/projects", data={}, follow_redirects=False)
    assert with_slash.status_code != 307
    assert with_slash.status_code == without.status_code == 422  # validation, not a redirect


def test_no_route_is_declared_with_a_trailing_slash():
    paths = [r.path for r in create_app().routes if getattr(r, "path", "/") != "/"]
    assert not [p for p in paths if p.endswith("/")]


def test_saved_urls_and_folders_lose_the_end_slash():
    from src.schemas.project import ProjectUpdate, trim_slash
    u = ProjectUpdate(target_odoo_url="http://demo.v160.localhost/", filestore_target_path="/srv/fs//",
                      odoo_source_path=" /opt/odoo/ ", filestore_source_path="/")
    assert u.target_odoo_url == "http://demo.v160.localhost"
    assert u.filestore_target_path == "/srv/fs"
    assert u.odoo_source_path == "/opt/odoo"
    assert u.filestore_source_path == "/"        # the root stays the root
    assert trim_slash("") is None and trim_slash(None) is None
