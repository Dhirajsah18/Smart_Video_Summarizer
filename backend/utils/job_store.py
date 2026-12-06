from contextlib import contextmanager
from datetime import datetime, timezone
import json
from queue import Empty, Full, LifoQueue

import pymysql


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


class JobStore:
    def __init__(self, host, port, user, password, database, table_name="video_jobs", pool_size=5):
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.database = database
        self.table_name = table_name
        self.pool_size = max(1, int(pool_size))
        self._pool = LifoQueue(maxsize=self.pool_size)

    def _new_connection(self):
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

    @contextmanager
    def _connection(self):
        conn = None
        try:
            conn = self._pool.get_nowait()
            conn.ping(reconnect=True)
        except Empty:
            conn = self._new_connection()
        except Exception:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            conn = self._new_connection()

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

    def _initialize(self):
        with self._connection() as conn:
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

    def mark_stale_jobs_failed(self, reason="Server restarted before processing completed."):
        now = _utc_now()
        with self._connection() as conn:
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
        with self._connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute("SELECT 1 AS ok")
                row = cursor.fetchone()
        return bool(row and row.get("ok") == 1)

    def create_job(self, *, job_id, filename, status="queued", stage="queued", progress=0):
        now = _utc_now()
        with self._connection() as conn:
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
        for key, value in fields.items():
            if key == "result":
                updates.append("result_json = %s")
                values.append(_json_dumps(value))
            elif key == "progress":
                updates.append("progress = %s")
                values.append(int(value))
            else:
                updates.append(f"{key} = %s")
                values.append(value)

        updates.append("updated_at = %s")
        values.append(_utc_now())
        values.append(job_id)

        with self._connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    f"UPDATE {self.table_name} SET {', '.join(updates)} WHERE job_id = %s",
                    values,
                )
                rowcount = cursor.rowcount
            conn.commit()
            return rowcount

    def get_job(self, job_id):
        with self._connection() as conn:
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

        if row is None:
            return None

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

    def list_jobs(self, limit=20):
        safe_limit = max(1, min(int(limit), 100))
        with self._connection() as conn:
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

        return [
            {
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
            for row in rows
        ]


def _json_dumps(value):
    import json

    return json.dumps(value, ensure_ascii=False)


def _json_loads(value):
    import json

    if not value:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None
