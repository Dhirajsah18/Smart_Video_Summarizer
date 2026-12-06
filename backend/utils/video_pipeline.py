import os
from pathlib import Path

from fastapi import HTTPException

from utils.diarize import add_speaker_diarization
from utils.extract_audio import extract_audio
from utils.moderation import (
    ModerationConfigError,
    ModerationRejectedError,
    ModerationRuntimeError,
    run_video_moderation,
)
from utils.rag import generate_suggested_questions
from utils.summarize import generate_time_key_points, summarize_text
from utils.transcribe import transcribe_audio


def format_timestamp(seconds):
    total = max(0, int(seconds))
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def parse_int_env(name, default):
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(str(value).strip())
    except ValueError:
        return default


def parse_float_env(name, default):
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return float(str(value).strip())
    except ValueError:
        return default


def update_job_safe(job_store, job_id, **fields):
    try:
        job_store.update_job(job_id, **fields)
    except Exception:
        pass


def ensure_moderation_passed(moderation_result):
    if not isinstance(moderation_result, dict):
        raise ModerationRuntimeError("Moderation did not return a valid result.")

    if not moderation_result.get("moderation_passed"):
        raise ModerationRejectedError(
            "Uploaded video failed safety moderation. Please upload a different video."
        )


def build_transcript_segments(segments):
    return [
        {
            "start": item["start"],
            "end": item["end"],
            "start_label": format_timestamp(item["start"]),
            "end_label": format_timestamp(item["end"]),
            "text": item["text"],
        }
        for item in segments
    ]


def build_processing_result(
    *,
    safe_name,
    normalized_task,
    normalized_summary_style,
    normalized_source_language,
    include_key_points_enabled,
    include_speaker_diarization_enabled,
    transcription_result,
    moderation_result,
    speaker_diarization,
    key_points,
    summary,
    transcript_segments,
    suggested_questions,
):
    return {
        "status": "success",
        "filename": safe_name,
        "summary": summary,
        "transcription_task": normalized_task,
        "summary_style": normalized_summary_style,
        "source_language": normalized_source_language,
        "include_key_points": include_key_points_enabled,
        "include_speaker_diarization": include_speaker_diarization_enabled,
        "detected_language": transcription_result.get("language"),
        "transcript_text": transcription_result.get("text", ""),
        "transcript_segments": transcript_segments,
        "speaker_diarization": speaker_diarization,
        "time_key_points": key_points,
        "suggested_questions": suggested_questions,
        "moderation": moderation_result,
    }


def process_video_pipeline(
    *,
    job_store,
    job_id,
    safe_name,
    video_path,
    audio_path,
    normalized_task,
    normalized_summary_style,
    normalized_source_language,
    whisper_language,
    include_key_points_enabled,
    include_speaker_diarization_enabled,
    summary_length,
):
    moderation_result = None
    transcription_result = None
    summary = ""
    key_points = []
    suggested_questions = []
    transcript_segments = []
    speaker_diarization = {
        "enabled": include_speaker_diarization_enabled,
        "method": "disabled",
        "available": False,
        "warning": None,
        "speakers": [],
    }

    try:
        update_job_safe(job_store, job_id, status="processing", stage="moderating", progress=15)
        moderation_result = run_video_moderation(
            video_path=str(video_path),
            enabled=os.getenv("CONTENT_MODERATION_ENABLED", "false"),
            api_url=os.getenv("CONTENT_MODERATION_API_URL", "").strip(),
            api_key=os.getenv("CONTENT_MODERATION_API_KEY", "").strip() or None,
            threshold=parse_float_env("CONTENT_MODERATION_THRESHOLD", 0.65),
            frame_interval_seconds=parse_int_env("CONTENT_MODERATION_FRAME_INTERVAL_SECONDS", 4),
            max_frames=parse_int_env("CONTENT_MODERATION_MAX_FRAMES", 6),
            timeout_seconds=parse_int_env("CONTENT_MODERATION_TIMEOUT_SECONDS", 20),
        )
        ensure_moderation_passed(moderation_result)

        update_job_safe(job_store, job_id, stage="extracting", progress=30)
        extract_audio(str(video_path), str(audio_path))

        update_job_safe(job_store, job_id, stage="transcribing", progress=50)
        transcription_result = transcribe_audio(
            str(audio_path),
            task=normalized_task,
            language=whisper_language,
        )
        text = transcription_result.get("text", "")
        segments = transcription_result.get("segments", [])

        update_job_safe(job_store, job_id, stage="summarizing", progress=75)
        summary = summarize_text(
            text,
            summary_length=summary_length,
            summary_style=normalized_summary_style,
        )
        key_points = generate_time_key_points(segments) if include_key_points_enabled else []
        suggested_questions = generate_suggested_questions(
            summary=summary,
            transcript_segments=segments,
            time_key_points=key_points,
        )
        transcript_segments = build_transcript_segments(segments)

        update_job_safe(job_store, job_id, stage="diarizing", progress=88)
        speaker_diarization_result = add_speaker_diarization(
            transcript_segments=transcript_segments,
            audio_path=str(audio_path),
            enabled=include_speaker_diarization_enabled,
        )
        transcript_segments = speaker_diarization_result.get("segments", transcript_segments)
        speaker_diarization = {
            "enabled": speaker_diarization_result.get("enabled", include_speaker_diarization_enabled),
            "method": speaker_diarization_result.get("method"),
            "available": speaker_diarization_result.get("available", False),
            "warning": speaker_diarization_result.get("warning"),
            "speakers": speaker_diarization_result.get("speakers", []),
        }

        for point in key_points:
            point["start_label"] = format_timestamp(point["start"])
            point["end_label"] = format_timestamp(point["end"])

        result = build_processing_result(
            safe_name=safe_name,
            normalized_task=normalized_task,
            normalized_summary_style=normalized_summary_style,
            normalized_source_language=normalized_source_language,
            include_key_points_enabled=include_key_points_enabled,
            include_speaker_diarization_enabled=include_speaker_diarization_enabled,
            transcription_result=transcription_result,
            moderation_result=moderation_result,
            speaker_diarization=speaker_diarization,
            key_points=key_points,
            summary=summary,
            transcript_segments=transcript_segments,
            suggested_questions=suggested_questions,
        )
        update_job_safe(
            job_store,
            job_id,
            status="completed",
            stage="completed",
            progress=100,
            result=result,
            error_message=None,
        )
        return result
    except ModerationRejectedError as exc:
        update_job_safe(
            job_store,
            job_id,
            status="failed",
            stage="moderation_rejected",
            progress=100,
            error_message=str(exc),
        )
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ModerationConfigError as exc:
        update_job_safe(
            job_store,
            job_id,
            status="failed",
            stage="moderation_config_error",
            progress=100,
            error_message=str(exc),
        )
        raise HTTPException(status_code=500, detail=f"Moderation configuration error: {exc}") from exc
    except ModerationRuntimeError as exc:
        update_job_safe(
            job_store,
            job_id,
            status="failed",
            stage="moderation_error",
            progress=100,
            error_message=str(exc),
        )
        raise HTTPException(status_code=502, detail=f"Moderation service error: {exc}") from exc
    except RuntimeError as exc:
        raw_error = str(exc)
        lowered_error = raw_error.lower()

        if "moov atom not found" in lowered_error or "invalid data found when processing input" in lowered_error:
            message = "Uploaded video is invalid or incomplete. Please re-export/download and upload again."
            update_job_safe(
                job_store,
                job_id,
                status="failed",
                stage="video_invalid",
                progress=100,
                error_message=message,
            )
            raise HTTPException(status_code=400, detail=message) from exc

        if "no such file or directory" in lowered_error and "ffmpeg" in lowered_error:
            message = "FFmpeg is not installed or not available in PATH on the backend server."
            update_job_safe(
                job_store,
                job_id,
                status="failed",
                stage="ffmpeg_missing",
                progress=100,
                error_message=message,
            )
            raise HTTPException(status_code=500, detail=message) from exc

        message = "Audio extraction failed. Please try another video file."
        update_job_safe(
            job_store,
            job_id,
            status="failed",
            stage="audio_extraction_failed",
            progress=100,
            error_message=message,
        )
        raise HTTPException(status_code=500, detail=message) from exc
    except HTTPException:
        raise
    except Exception as exc:
        message = f"Failed to process video: {exc}"
        update_job_safe(
            job_store,
            job_id,
            status="failed",
            stage="processing_failed",
            progress=100,
            error_message=message,
        )
        raise HTTPException(status_code=500, detail="Failed to process video.") from exc
    finally:
        if Path(video_path).exists():
            Path(video_path).unlink()
        if Path(audio_path).exists():
            Path(audio_path).unlink()
