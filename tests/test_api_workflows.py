"""End-to-end API workflow through the live tailer."""

from fastapi.testclient import TestClient

from signaldeck.app import create_app
from tests.conftest import wait_for


def test_api_live_monitoring_and_source_pause(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDECK_MODEL", "nonexistent-test-model")
    watched = tmp_path / "live"
    watched.mkdir()
    path = watched / "test.log"
    path.write_text("INFO worker: ready\n")
    with TestClient(create_app(tmp_path / "data")) as client:
        response = client.post("/api/sources", json={"path": str(watched)})
        assert response.status_code == 201
        source = response.json()
        wait_for(lambda: client.get("/api/logs?mode=live").json())
        with path.open("a") as output:
            output.write("ERROR worker: database owner cannot open file\n")
        incidents = wait_for(lambda: client.get("/api/incidents?mode=live").json())
        detail = client.get(f'/api/incidents/{incidents[0]["id"]}').json()
        assert detail["events"][0]["severity"] == "ERROR"
        assert detail["context"][0]["message"] == "ready"
        assert client.get("/api/dashboard?minutes=15").json()["events"] == 2
        assert client.patch(f'/api/sources/{source["id"]}', json={"active": False}).status_code == 200
        assert client.post("/api/sources", json={"path": str(path)}).status_code == 409
        assert client.post("/api/demo", headers={"Origin": "https://outside.example"}, json={"action": "start"}).status_code == 403
        uploaded = client.post("/api/import", files={"file": ("demo.log", b"WARN app: historical warning", "text/plain")})
        assert uploaded.json()["inserted"] == 1
