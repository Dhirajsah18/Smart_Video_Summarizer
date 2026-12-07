from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
from queue import Empty, Full, LifoQueue
import sqlite3
import threading

import pymysql


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


class JobStore:
    def __init__(
        self,
        host="127.0.0.1",
        port=3306,
        user="root",
        password="",
        database="ai_video_summarizer",
        table_name="video_jobs",
        pool_size=5,
        backend="auto",
        sqlite_path="outputs/job_history.sqlite3",
    ):
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.database = database
        self.table_name = table_name
        self.pool_size = max(1, int(pool_size))
        self.configured_backend = (backend or "auto").strip().lower()
        self.sqlite_path = Path(sqlite_path)
        self._pool = LifoQueue(maxsize=self.pool_size)
        self._sqlite_lock = threading.Lock()
        self._sqlite_conn = None
        self.active_backend = "sqlite" if self.configured_backend == "sqlite" else "mysql"

    def _new_mysql_connection(self):
        return pymysql.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=self.database,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
        )

    def _get_sqlite_connection(self):
        if self._sqlite_conn is None:
            self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.sqlite_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            self._sqlite_conn = conn
        return self._sqlite_conn

    @contextmanager
    def _mysql_connection(self):
        conn = None
        try:
            conn = self._pool.get_nowait()
            conn.ping(reconnect=True)
        except Empty:
            conn = self._new_mysql_connection()
        except Exception:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            conn = self._new_mysql_connection()

        try:
            yield conn
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
            raise
        else:
            try:
                self._pool.put_nowait(conn)
            except Full:
                try:
                    conn.close()
                except Exception:
                    pass

    def close(self):
        while True:
            try:
                conn = self._pool.get_nowait()
            except Empty:
                break
            try:
                conn.close()
            except Exception:
                pass

        with self._sqlite_lock:
            if self._sqlite_conn is not None:
                try:
                    self._sqlite_conn.close()
                except Exception:
                    pass
                self._sqlite_conn = None

    def _initialize_mysql(self):
        with self._mysql_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS {self.table_name} (
                        job_id VARCHAR(64) PRIMARY KEY,
                        filename VARCHAR(512) NOT NULL,
                        status VARCHAR(64) NOT NULL,
                        stage VARCHAR(64) NOT NULL,
                        progress INT NOT NULL DEFAULT 0,
                        result_json LONGTEXT NULL,
                        error_message TEXT NULL,
                        created_at VARCHAR(64) NOT NULL,
                        updated_at VARCHAR(64) NOT NULL,
                        INDEX idx_status (status),
                        INDEX idx_updated_at (updated_at)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                    """
                )
            conn.commit()

    def _initialize_sqlite(self):
        with self._sqlite_lock:
            conn = self._get_sqlite_connection()
            conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {self.table_name} (
                    job_id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    progress INTEGER NOT NULL DEFAULT 0,
                    result_json TEXT NULL,
                    error_message TEXT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{self.table_name}_status ON {self.table_name} (status)"
            )
            conn.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{self.table_name}_updated_at ON {self.table_name} (updated_at)"
            )
            conn.commit()

    def _initialize(self):
        if self.configured_backend == "sqlite":
            self.active_backend = "sqlite"
            self._initialize_sqlite()
            return

        if self.configured_backend == "mysql":
            self.active_backend = "mysql"
            self._initialize_mysql()
            return

        # "auto" mode: prefer MySQL if reachable, otherwise fall back to local SQLite.
        try:
            self.active_backend = "mysql"
            self._initialize_mysql()
        except Exception:
            self.active_backend = "sqlite"
            self._initialize_sqlite()

    def mark_stale_jobs_failed(self, reason="Server restarted before processing completed."):
        now = _utc_now()
        if self.active_backend == "sqlite":
            with self._sqlite_lock:
                conn = self._get_sqlite_connection()
                cursor = conn.execute(
                    f"""
                    UPDATE {self.table_name}
                    SET status = 'failed',
                        stage = 'processing_failed',
                        error_message = COALESCE(error_message, ?),
                        updated_at = ?
                    WHERE status IN ('queued', 'processing')
                    """,
                    (reason, now),
                )
                conn.commit()
                return cursor.rowcount

        with self._mysql_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {self.table_name}
                    SET status = 'failed',
                        stage = 'processing_failed',
                        error_message = COALESCE(error_message, %s),
                        updated_at = %s
                    WHERE status IN ('queued', 'processing')
                    """,
                    (reason, now),
                )
                rowcount = cursor.rowcount
            conn.commit()
            return rowcount

    def check_connection(self):
        if self.active_backend == "sqlite":
            with self._sqlite_lock:
                conn = self._get_sqlite_connection()
                row = conn.execute("SELECT 1 AS ok").fetchone()
                return bool(row and row["ok"] == 1)

        with self._mysql_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute("SELECT 1 AS ok")
                row = cursor.fetchone()
        return bool(row and row.get("ok") == 1)

    def create_job(self, *, job_id, filename, status="queued", stage="queued", progress=0):
        now = _utc_now()
        if self.active_backend == "sqlite":
            with self._sqlite_lock:
                conn = self._get_sqlite_connection()
                conn.execute(
                    f"""
                    INSERT INTO {self.table_name}
                    (job_id, filename, status, stage, progress, result_json, error_message, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, NULL, NULL, ?, ?)
                    ON CONFLICT(job_id) DO UPDATE SET
                        filename = excluded.filename,
                        status = excluded.status,
                        stage = excluded.stage,
                        progress = excluded.progress,
                        result_json = NULL,
                        error_message = NULL,
                        updated_at = excluded.updated_at
                    """,
                    (job_id, filename, status, stage, int(progress), now, now),
                )
                conn.commit()
            return

        with self._mysql_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {self.table_name}
                    (job_id, filename, status, stage, progress, result_json, error_message, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, NULL, NULL, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        filename = VALUES(filename),
                        status = VALUES(status),
                        stage = VALUES(stage),
                        progress = VALUES(progress),
                        result_json = NULL,
                        error_message = NULL,
                        updated_at = VALUES(updated_at)
                    """,
                    (job_id, filename, status, stage, int(progress), now, now),
                )
            conn.commit()

    def update_job(self, job_id, **fields):
        if not fields:
            return 0

        allowed = {"filename", "status", "stage", "progress", "result", "error_message"}
        unknown = sorted(set(fields) - allowed)
        if unknown:
            raise ValueError(f"Unsupported job fields: {', '.join(unknown)}")

        updates = []
        values = []
        placeholder = "?" if self.active_backend == "sqlite" else "%s"
        for key, value in fields.items():
            if key == "result":
                updates.append(f"result_json = {placeholder}")
                values.append(_json_dumps(value))
            elif key == "progress":
                updates.append(f"progress = {placeholder}")
                values.append(int(value))
            else:
                updates.append(f"{key} = {placeholder}")
                values.append(value)

        updates.append(f"updated_at = {placeholder}")
        values.append(_utc_now())
        values.append(job_id)

        if self.active_backend == "sqlite":
            with self._sqlite_lock:
                conn = self._get_sqlite_connection()
                cursor = conn.execute(
                    f"UPDATE {self.table_name} SET {', '.join(updates)} WHERE job_id = ?",
                    values,
                )
                conn.commit()
                return cursor.rowcount

        with self._mysql_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"UPDATE {self.table_name} SET {', '.join(updates)} WHERE job_id = %s",
                    values,
                )
                rowcount = cursor.rowcount
            conn.commit()
            return rowcount

    def get_job(self, job_id):
        if self.active_backend == "sqlite":
            with self._sqlite_lock:
                conn = self._get_sqlite_connection()
                row = conn.execute(
                    f"""
                    SELECT job_id, filename, status, stage, progress, result_json, error_message, created_at, updated_at
                    FROM {self.table_name}
                    WHERE job_id = ?
                    """,
                    (job_id,),
                ).fetchone()
            return _format_job_row(dict(row)) if row is not None else None

        with self._mysql_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT job_id, filename, status, stage, progress, result_json, error_message, created_at, updated_at
                    FROM {self.table_name}
                    WHERE job_id = %s
                    """,
                    (job_id,),
                )
                row = cursor.fetchone()

        return _format_job_row(row) if row is not None else None

    def list_jobs(self, limit=20):
        safe_limit = max(1, min(int(limit), 100))
        if self.active_backend == "sqlite":
            with self._sqlite_lock:
                conn = self._get_sqlite_connection()
                rows = conn.execute(
                    f"""
                    SELECT job_id, filename, status, stage, progress, result_json, error_message, created_at, updated_at
                    FROM {self.table_name}
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
            return [_format_job_row(dict(row)) for row in rows]

        with self._mysql_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT job_id, filename, status, stage, progress, result_json, error_message, created_at, updated_at
                    FROM {self.table_name}
                    ORDER BY updated_at DESC
                    LIMIT %s
                    """,
                    (safe_limit,),
                )
                rows = cursor.fetchall()

        return [_format_job_row(row) for row in rows]


def _format_job_row(row):
    return {
        "job_id": row["job_id"],
        "filename": row["filename"],
        "status": row["status"],
        "stage": row["stage"],
        "progress": row["progress"],
        "result": _json_loads(row.get("result_json")),
        "error_message": row.get("error_message"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _json_dumps(value):
    return json.dumps(value, ensure_ascii=False)


def _json_loads(value):
    if not value:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None
