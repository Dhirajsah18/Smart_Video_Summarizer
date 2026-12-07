import io
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient
import main as backend_main


class FakeJobStore:
    def __init__(self):
        self.jobs = {}

    def _initialize(self):
        return None

    def mark_stale_jobs_failed(self, reason="restarted"):
        return 0

    def check_connection(self):
        return True

    def create_job(self, *, job_id, filename, status="queued", stage="queued", progress=0):
        self.jobs[job_id] = {
            "job_id": job_id,
            "filename": filename,
            "status": status,
            "stage": stage,
            "progress": progress,
            "result": None,
            "error_message": None,
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        }

    def get_job(self, job_id):
        return self.jobs.get(job_id)

    def list_jobs(self, limit=20):
        return list(self.jobs.values())[:limit]

    def close(self):
        return None


def _make_client():
    backend_main.app.state.job_store = FakeJobStore()
    return TestClient(backend_main.app)


def test_index_and_health():
    client = _make_client()
    res = client.get("/")
    assert res.status_code == 200
    assert "Running" in res.json()["message"]

    health = client.get("/health/startup")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"


def test_process_video_rejects_invalid_extension():
    client = _make_client()
    files = {"file": ("notes.txt", io.BytesIO(b"hello"), "text/plain")}
    res = client.post("/process-video", files=files)
    assert res.status_code == 400
    assert "Unsupported video format" in res.json()["detail"]


def test_process_video_url_rejects_invalid_url():
    client = _make_client()
    res = client.post("/process-video-url", json={"url": "not-a-valid-url"})
    assert res.status_code == 400
    assert "http://" in res.json()["detail"]


def test_get_video_job_not_found():
    client = _make_client()
    res = client.get("/video-jobs/does-not-exist")
    assert res.status_code == 404


def test_ask_video_endpoint(monkeypatch):
    monkeypatch.setattr("utils.rag._semantic_chunk_scores", lambda q, c: None)
    client = _make_client()
    payload = {
        "question": "What does Whisper do?",
        "transcript_text": "Whisper transcribes speech into timestamped text segments.",
        "transcript_segments": [
            {"start": 0.0, "end": 10.0, "text": "Whisper transcribes speech into timestamped text segments."}
        ],
    }
    res = client.post("/ask-video", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["grounded"] is True
    assert "Whisper" in data["answer"]


def test_sqlite_job_store_crud(tmp_path):
    from utils.job_store import JobStore

    db_file = tmp_path / "test_jobs.sqlite3"
    store = JobStore(backend="sqlite", sqlite_path=str(db_file))
    store._initialize()
    assert store.check_connection() is True

    store.create_job(job_id="job-1", filename="sample.mp4", status="queued", stage="uploading", progress=5)
    job = store.get_job("job-1")
    assert job["filename"] == "sample.mp4"
    assert job["progress"] == 5

    store.update_job("job-1", status="completed", stage="completed", progress=100, result={"summary": "Done"})
    updated = store.get_job("job-1")
    assert updated["status"] == "completed"
    assert updated["result"]["summary"] == "Done"
    assert len(store.list_jobs()) == 1
    store.close()
