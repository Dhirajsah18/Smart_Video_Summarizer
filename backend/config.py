import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass


def parse_bool(value, default=True):
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


UPLOAD_DIR = Path("uploads")
OUTPUT_DIR = Path("outputs")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

MAX_UPLOAD_SIZE_MB = max(1, int(os.getenv("MAX_UPLOAD_SIZE_MB", "250")))
MAX_UPLOAD_SIZE_BYTES = MAX_UPLOAD_SIZE_MB * 1024 * 1024
ALLOWED_VIDEO_EXTENSIONS = {
    ext.strip().lower() if ext.strip().startswith(".") else f".{ext.strip().lower()}"
    for ext in os.getenv(
        "ALLOWED_VIDEO_EXTENSIONS",
        ".mp4,.mov,.avi,.mkv,.webm,.m4v",
    ).split(",")
    if ext.strip()
}
CLEANUP_TEMP_FILES = parse_bool(os.getenv("CLEANUP_TEMP_FILES", "true"), default=True)
DB_BACKEND = os.getenv("DB_BACKEND", "auto").strip().lower() or "auto"
DB_POOL_SIZE = max(1, int(os.getenv("DB_POOL_SIZE", "5")))
SQLITE_DB_PATH = os.getenv("SQLITE_DB_PATH", str(OUTPUT_DIR / "job_history.sqlite3")).strip() or str(
    OUTPUT_DIR / "job_history.sqlite3"
)

ALLOWED_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174",
    ).split(",")
    if origin.strip()
]

ALLOWED_ORIGIN_REGEX = (
    os.getenv("ALLOWED_ORIGIN_REGEX", "").strip()
    or r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
)

ALLOW_ALL_ORIGINS = "*" in ALLOWED_ORIGINS
ASYNC_VIDEO_PROCESSING = parse_bool(os.getenv("ASYNC_VIDEO_PROCESSING", "true"), default=True)
VIDEO_PROCESSING_WORKERS = max(1, int(os.getenv("VIDEO_PROCESSING_WORKERS", "2")))

MYSQL_HOST = os.getenv("MYSQL_HOST", "127.0.0.1").strip() or "127.0.0.1"
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "root").strip() or "root"
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "").strip()
MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "ai_video_summarizer").strip() or "ai_video_summarizer"
MYSQL_TABLE = os.getenv("MYSQL_TABLE", "video_jobs").strip() or "video_jobs"

LANGUAGE_ALIASES = {
    "hinglish": "hi",
    "hi-en": "hi",
    "hindi-english": "hi",
}
