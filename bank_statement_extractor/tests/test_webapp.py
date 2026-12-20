import os
import time
from pathlib import Path

from fastapi.testclient import TestClient
from test_integration import make_xlsx
from statement_extractor import webapp
from fastapi import FastAPI

app = FastAPI()
app.include_router(webapp.router, prefix="/api")
app.router.add_event_handler("shutdown", webapp.cleanup_jobs)   # the host app registers the same hook
client = TestClient(app)


def run_job(tmp_path, test_client=client):
    make_xlsx(tmp_path / "s.xlsx")
    with open(tmp_path / "s.xlsx", "rb") as fh:
        job = test_client.post("/api/extract", files={"file": ("s.xlsx", fh.read())}).json()["job_id"]
    for _ in range(50):
        if test_client.get(f"/api/jobs/{job}").json()["status"] != "running":
            break
        time.sleep(0.1)
    return job


def test_upload_list_edit_export(tmp_path):
    job = run_job(tmp_path)
    assert client.get(f"/api/jobs/{job}").json()["status"] == "done"
    rows = client.get(f"/api/jobs/{job}/transactions").json()
    assert len(rows) == 4 and rows[0]["sender_name"] == "RAVI K"
    r = client.patch(f"/api/jobs/{job}/transactions/1", json={"fields": {"sender_name": "RAVI KUMAR"}, "reviewed": True})
    assert r.status_code == 200 and r.json()["edited_fields"] == {"sender_name": "RAVI K"} and r.json()["reviewed"]
    # the original description can never be edited
    assert client.patch(f"/api/jobs/{job}/transactions/1", json={"fields": {"original_description": "x"}}).status_code == 400
    assert client.patch(f"/api/jobs/{job}/transactions/1", json={"amount": "12,3.00"}).status_code == 400
    x = client.get(f"/api/jobs/{job}/export.xlsx")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    c = client.get(f"/api/jobs/{job}/export.csv")
    text = c.content.decode("utf-8-sig")
    assert "RAVI KUMAR" in text and "Manually Corrected" in text and ",sender_name," in text


def test_rejects_bad_upload():
    assert client.post("/api/extract", files={"file": ("a.txt", b"x")}).status_code == 400


def test_shutdown_removes_job_files(tmp_path, monkeypatch):
    monkeypatch.setattr("statement_extractor.webapp.tempfile.tempdir", str(tmp_path))
    with TestClient(app) as test_client:
        job = run_job(tmp_path, test_client)
        job_folder = webapp.JOBS[job]["folder"]
        assert os.path.isdir(job_folder)
        test_client.get(f"/api/jobs/{job}/export.xlsx")
        assert os.path.isfile(os.path.join(job_folder, "s_extracted.xlsx"))
    assert not Path(job_folder).exists()
