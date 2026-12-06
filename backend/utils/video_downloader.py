from pathlib import Path
from urllib.parse import urlparse


class VideoDownloadError(RuntimeError):
    pass


def validate_video_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Video URL is required.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Please provide a valid http:// or https:// video URL.")
    return cleaned


def download_video_from_url(url: str, output_dir: Path, request_id: str, max_filesize_bytes: int | None = None) -> tuple[Path, str]:
    """Download a video from YouTube or another public URL using yt-dlp."""
    cleaned_url = validate_video_url(url)

    try:
        import yt_dlp
    except ImportError as exc:
        raise VideoDownloadError(
            "yt-dlp is not installed on the backend. Install yt-dlp to process video URLs."
        ) from exc

    output_dir.mkdir(parents=True, exist_ok=True)
    out_template = str(output_dir / f"{request_id}_%(id)s.%(ext)s")

    ydl_opts = {
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "outtmpl": out_template,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    if max_filesize_bytes and max_filesize_bytes > 0:
        ydl_opts["max_filesize"] = max_filesize_bytes

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(cleaned_url, download=True)
            if info is None:
                raise VideoDownloadError("Could not extract video metadata from the provided URL.")
            downloaded_path = Path(ydl.prepare_filename(info))
            if not downloaded_path.exists():
                mp4_candidate = downloaded_path.with_suffix(".mp4")
                if mp4_candidate.exists():
                    downloaded_path = mp4_candidate
                else:
                    matches = list(output_dir.glob(f"{request_id}_*"))
                    if not matches:
                        raise VideoDownloadError("Downloaded video file could not be located on disk.")
                    downloaded_path = matches[0]

            title = (info.get("title") or downloaded_path.stem).strip()
            safe_title = "".join(ch if ch.isalnum() or ch in " ._-" else "_" for ch in title)[:80].strip() or "remote_video"
            return downloaded_path, f"{safe_title}{downloaded_path.suffix or '.mp4'}"
    except VideoDownloadError:
        raise
    except Exception as exc:
        raise VideoDownloadError(f"Failed to download video from URL: {exc}") from exc
