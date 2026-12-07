from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from config import (
    ALLOWED_ORIGINS,
    ALLOWED_ORIGIN_REGEX,
    ALLOW_ALL_ORIGINS,
    ASYNC_VIDEO_PROCESSING,
    DB_BACKEND,
    DB_POOL_SIZE,
    MYSQL_DATABASE,
    MYSQL_HOST,
    MYSQL_PASSWORD,
    MYSQL_PORT,
    MYSQL_TABLE,
    MYSQL_USER,
    OUTPUT_DIR,
    SQLITE_DB_PATH,
    VIDEO_PROCESSING_WORKERS,
)
from routes import video_router
from utils.job_store import JobStore

app = FastAPI()
app.include_router(video_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if ALLOW_ALL_ORIGINS else ALLOWED_ORIGINS,
    allow_origin_regex=ALLOWED_ORIGIN_REGEX,
    allow_credentials=not ALLOW_ALL_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.state.output_dir = OUTPUT_DIR
app.state.job_store = JobStore(
    host=MYSQL_HOST,
    port=MYSQL_PORT,
    user=MYSQL_USER,
    password=MYSQL_PASSWORD,
    database=MYSQL_DATABASE,
    table_name=MYSQL_TABLE,
    pool_size=DB_POOL_SIZE,
    backend=DB_BACKEND,
    sqlite_path=SQLITE_DB_PATH,
)
app.state.processing_executor = ThreadPoolExecutor(max_workers=VIDEO_PROCESSING_WORKERS)
app.state.async_video_processing = ASYNC_VIDEO_PROCESSING
app.state.db_startup_status = {
    "connected": False,
    "checked_at": None,
    "error": "Startup check not run yet.",
}


@app.get("/")
def index():
    return {"message": "AI Video Summarization Backend Running!"}


@app.get("/health/startup")
def startup_health_check():
    checked_at = datetime.now(timezone.utc).isoformat()
    db_error = None
    db_connected = False

    try:
        db_connected = app.state.job_store.check_connection()
    except Exception as exc:
        db_error = str(exc)

    app.state.db_startup_status = {
        "connected": db_connected,
        "checked_at": checked_at,
        "error": db_error,
    }

    db_type = getattr(app.state.job_store, "active_backend", "mysql")
    payload = {
        "status": "ok" if db_connected else "degraded",
        "service": "ai-video-summarizer-backend",
        "db": {
            "type": db_type,
            "connected": db_connected,
            "host": MYSQL_HOST if db_type == "mysql" else "local",
            "port": MYSQL_PORT if db_type == "mysql" else None,
            "database": MYSQL_DATABASE if db_type == "mysql" else str(SQLITE_DB_PATH),
            "table": MYSQL_TABLE,
            "checked_at": checked_at,
            "error": db_error,
        },
    }
    return JSONResponse(status_code=200 if db_connected else 503, content=payload)


@app.on_event("startup")
def _startup():
    checked_at = datetime.now(timezone.utc).isoformat()
    try:
        app.state.job_store._initialize()
        app.state.job_store.mark_stale_jobs_failed()
        app.state.db_startup_status = {
            "connected": True,
            "checked_at": checked_at,
            "error": None,
        }
    except Exception as exc:
        app.state.db_startup_status = {
            "connected": False,
            "checked_at": checked_at,
            "error": str(exc),
        }


@app.on_event("shutdown")
def _shutdown():
    app.state.processing_executor.shutdown(wait=False, cancel_futures=False)
    app.state.job_store.close()
