import asyncio
import json
import logging
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse

from config import (
    ALLOWED_VIDEO_EXTENSIONS,
    LANGUAGE_ALIASES,
    MAX_UPLOAD_SIZE_BYTES,
    MAX_UPLOAD_SIZE_MB,
    UPLOAD_DIR,
    parse_bool,
)
from schemas import VideoQuestionRequest, VideoUrlRequest
from utils.rag import answer_question_from_transcript
from utils.summarize import SUPPORTED_SUMMARY_STYLES
from utils.video_downloader import VideoDownloadError, download_video_from_url, validate_video_url
from utils.video_pipeline import format_timestamp, process_video_pipeline, update_job_safe

router = APIRouter()
logger = logging.getLogger(__name__)


def _validate_processing_options(
    *,
    transcription_task: str,
    summary_style: str,
    source_language: str,
):
    normalized_task = (transcription_task or "translate").strip().lower()
    if normalized_task not in {"transcribe", "translate"}:
        raise HTTPException(
            status_code=400,
            detail="Invalid transcription_task. Use 'transcribe' or 'translate'.",
        )

    normalized_summary_style = (summary_style or "general").strip().lower()
    if normalized_summary_style not in SUPPORTED_SUMMARY_STYLES:
        supported_styles = ", ".join(sorted(SUPPORTED_SUMMARY_STYLES))
        raise HTTPException(
            status_code=400,
            detail=f"Invalid summary_style. Use one of: {supported_styles}.",
        )

    normalized_source_language = (source_language or "auto").strip().lower()
    normalized_source_language = LANGUAGE_ALIASES.get(normalized_source_language, normalized_source_language)
    if normalized_source_language == "auto":
        whisper_language = None
    else:
        if not normalized_source_language.isalpha() or len(normalized_source_language) != 2:
            raise HTTPException(
                status_code=400,
                detail="Invalid source_language. Use 'auto' or a 2-letter language code like 'fr'.",
            )
        whisper_language = normalized_source_language

    return normalized_task, normalized_summary_style, normalized_source_language, whisper_language


def _process_url_job(
    *,
    job_store,
    job_id,
    url,
    audio_path,
    normalized_task,
    normalized_summary_style,
    normalized_source_language,
    whisper_language,
    include_key_points_enabled,
    include_speaker_diarization_enabled,
    summary_length,
):
    video_path = None
    try:
        update_job_safe(job_store, job_id, status="processing", stage="downloading", progress=10)
        video_path, safe_name = download_video_from_url(
            url=url,
            output_dir=UPLOAD_DIR,
            request_id=job_id,
            max_filesize_bytes=MAX_UPLOAD_SIZE_BYTES,
        )
        update_job_safe(job_store, job_id, filename=safe_name)
    except VideoDownloadError as exc:
        update_job_safe(
            job_store,
            job_id,
            status="failed",
            stage="download_failed",
            progress=100,
            error_message=str(exc),
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        message = f"Failed to download video URL: {exc}"
        update_job_safe(
            job_store,
            job_id,
            status="failed",
            stage="download_failed",
            progress=100,
            error_message=message,
        )
        raise HTTPException(status_code=500, detail=message) from exc

    return process_video_pipeline(
        job_store=job_store,
        job_id=job_id,
        safe_name=safe_name,
        video_path=video_path,
        audio_path=audio_path,
        normalized_task=normalized_task,
        normalized_summary_style=normalized_summary_style,
        normalized_source_language=normalized_source_language,
        whisper_language=whisper_language,
        include_key_points_enabled=include_key_points_enabled,
        include_speaker_diarization_enabled=include_speaker_diarization_enabled,
        summary_length=summary_length,
    )


@router.post("/process-video")
async def process_video(
    request: Request,
    file: UploadFile = File(...),
    summary_length: str = Form("medium"),
    summary_style: str = Form("general"),
    transcription_task: str = Form("translate"),
    source_language: str = Form("auto"),
    include_key_points: str = Form("true"),
    include_speaker_diarization: str = Form("false"),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="File name is missing.")

    safe_name = Path(file.filename).name
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_VIDEO_EXTENSIONS:
        allowed_list = ", ".join(sorted(ALLOWED_VIDEO_EXTENSIONS))
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported video format '{ext or 'unknown'}'. Allowed formats: {allowed_list}.",
        )

    normalized_task, normalized_summary_style, normalized_source_language, whisper_language = (
        _validate_processing_options(
            transcription_task=transcription_task,
            summary_style=summary_style,
            source_language=source_language,
        )
    )

    include_key_points_enabled = parse_bool(include_key_points, default=True)
    include_speaker_diarization_enabled = parse_bool(include_speaker_diarization, default=False)

    request_id = uuid4().hex
    video_path = UPLOAD_DIR / f"{request_id}_{safe_name}"
    audio_path = request.app.state.output_dir / f"{request_id}.wav"

    try:
        total_bytes = 0
        with video_path.open("wb") as buffer:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_SIZE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Uploaded video exceeds the maximum allowed size of {MAX_UPLOAD_SIZE_MB} MB.",
                    )
                buffer.write(chunk)

        if total_bytes == 0:
            raise HTTPException(status_code=400, detail="Uploaded video file is empty.")

        request.app.state.job_store.create_job(
            job_id=request_id,
            filename=safe_name,
            status="queued",
            stage="uploading",
            progress=5,
        )

        if request.app.state.async_video_processing:
            request.app.state.processing_executor.submit(
                process_video_pipeline,
                job_store=request.app.state.job_store,
                job_id=request_id,
                safe_name=safe_name,
                video_path=video_path,
                audio_path=audio_path,
                normalized_task=normalized_task,
                normalized_summary_style=normalized_summary_style,
                normalized_source_language=normalized_source_language,
                whisper_language=whisper_language,
                include_key_points_enabled=include_key_points_enabled,
                include_speaker_diarization_enabled=include_speaker_diarization_enabled,
                summary_length=summary_length,
            )
            return JSONResponse(
                status_code=202,
                content={
                    "status": "queued",
                    "job_id": request_id,
                    "message": "Video upload accepted. Poll the job status endpoint for progress.",
                },
            )

        result = process_video_pipeline(
            job_store=request.app.state.job_store,
            job_id=request_id,
            safe_name=safe_name,
            video_path=video_path,
            audio_path=audio_path,
            normalized_task=normalized_task,
            normalized_summary_style=normalized_summary_style,
            normalized_source_language=normalized_source_language,
            whisper_language=whisper_language,
            include_key_points_enabled=include_key_points_enabled,
            include_speaker_diarization_enabled=include_speaker_diarization_enabled,
            summary_length=summary_length,
        )
    except HTTPException:
        if video_path.exists():
            video_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        logger.exception("Unhandled error in /process-video")
        if video_path.exists():
            video_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Failed to process video.") from exc
    finally:
        await file.close()

    return result


@router.post("/process-video-url")
def process_video_url(request: Request, payload: VideoUrlRequest):
    try:
        cleaned_url = validate_video_url(payload.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    normalized_task, normalized_summary_style, normalized_source_language, whisper_language = (
        _validate_processing_options(
            transcription_task=payload.transcription_task,
            summary_style=payload.summary_style,
            source_language=payload.source_language,
        )
    )

    request_id = uuid4().hex
    audio_path = request.app.state.output_dir / f"{request_id}.wav"

    request.app.state.job_store.create_job(
        job_id=request_id,
        filename=cleaned_url,
        status="queued",
        stage="downloading",
        progress=5,
    )

    if request.app.state.async_video_processing:
        request.app.state.processing_executor.submit(
            _process_url_job,
            job_store=request.app.state.job_store,
            job_id=request_id,
            url=cleaned_url,
            audio_path=audio_path,
            normalized_task=normalized_task,
            normalized_summary_style=normalized_summary_style,
            normalized_source_language=normalized_source_language,
            whisper_language=whisper_language,
            include_key_points_enabled=payload.include_key_points,
            include_speaker_diarization_enabled=payload.include_speaker_diarization,
            summary_length=payload.summary_length,
        )
        return JSONResponse(
            status_code=202,
            content={
                "status": "queued",
                "job_id": request_id,
                "message": "Video URL accepted. Poll or stream the job status endpoint for progress.",
            },
        )

    return _process_url_job(
        job_store=request.app.state.job_store,
        job_id=request_id,
        url=cleaned_url,
        audio_path=audio_path,
        normalized_task=normalized_task,
        normalized_summary_style=normalized_summary_style,
        normalized_source_language=normalized_source_language,
        whisper_language=whisper_language,
        include_key_points_enabled=payload.include_key_points,
        include_speaker_diarization_enabled=payload.include_speaker_diarization,
        summary_length=payload.summary_length,
    )


@router.get("/video-jobs/{job_id}/stream")
async def stream_video_job(request: Request, job_id: str):
    initial_job = request.app.state.job_store.get_job(job_id)
    if initial_job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    async def event_generator():
        last_signature = None
        while True:
            if await request.is_disconnected():
                break

            job = request.app.state.job_store.get_job(job_id)
            if job is None:
                yield f"event: error\ndata: {json.dumps({'detail': 'Job not found.'})}\n\n"
                break

            signature = (job.get("status"), job.get("stage"), job.get("progress"), job.get("updated_at"))
            if signature != last_signature:
                last_signature = signature
                yield f"data: {json.dumps(job, ensure_ascii=False)}\n\n"

            if job.get("status") in {"completed", "failed"}:
                break

            await asyncio.sleep(1.0)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/video-jobs/{job_id}")
def get_video_job(request: Request, job_id: str):
    job = request.app.state.job_store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


@router.get("/video-jobs")
def list_video_jobs(request: Request, limit: int = 20):
    return {"jobs": request.app.state.job_store.list_jobs(limit=limit)}


@router.post("/ask-video")
def ask_video_question(payload: VideoQuestionRequest):
    try:
        result = answer_question_from_transcript(
            payload.question,
            payload.transcript_text,
            payload.transcript_segments,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Failed to answer the video question.") from exc

    for item in result.get("sources", []):
        item["start_label"] = format_timestamp(item["start"])
        item["end_label"] = format_timestamp(item["end"])

    return result
