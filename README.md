# Smart Video Summarizer

AI-powered full-stack app that processes videos and returns:

- Transcript (optional speaker diarization)
- Summary
- Time-based key points
- Suggested follow-up questions
- Transcript-grounded Q&A

## Architecture

### Backend

- FastAPI app entry: `backend/main.py`
- Config: `backend/config.py`
- Routes: `backend/routes/video.py`
- Schemas: `backend/schemas.py`
- Processing pipeline: `backend/utils/video_pipeline.py`
- Job store: MySQL via `backend/utils/job_store.py`

### Frontend

- React + Vite app in `frontend/`
- API base URL via `VITE_API_URL`

## Project Structure

```text
AI-video_summarizer/
├── .github/
│   └── workflows/
│       └── ci.yml
├── README.md
├── backend/
│   ├── .env.example
│   ├── config.py
│   ├── Dockerfile
│   ├── main.py
│   ├── render-build.sh
│   ├── requirements.txt
│   ├── schemas.py
│   ├── routes/
│   │   ├── __init__.py
│   │   └── video.py
│   ├── tests/
│   │   ├── test_api.py
│   │   └── test_rag.py
│   ├── uploads/
│   └── utils/
│       ├── diarize.py
│       ├── extract_audio.py
│       ├── job_store.py
│       ├── moderation.py
│       ├── rag.py
│       ├── summarize.py
│       ├── transcribe.py
│       ├── video_downloader.py
│       └── video_pipeline.py
└── frontend/
    ├── .env.example
    ├── eslint.config.js
    ├── index.html
    ├── package.json
    ├── vite.config.js
    └── src/
        ├── api.js
        ├── App.jsx
        ├── index.css
        ├── main.jsx
        ├── hooks/
        │   └── useVideoJob.js
        ├── utils/
        │   └── exportSummary.js
        └── components/
            ├── AppHeader.jsx
            ├── ProcessingProgress.jsx
            ├── QuestionAnswerPanel.jsx
            ├── ResultsSection.jsx
            └── UploadSection.jsx
```

## Features

- Upload video files or process YouTube / public video URLs (`yt-dlp`)
- Whisper transcription (`faster-whisper` or `openai-whisper`, `translate` / `transcribe`, Hinglish support)
- Summary lengths: `short`, `medium`, `long`
- Summary styles: `general`, `business`, `student`, `casual`
- Time key points with anti-repetition cleanup & clickable timestamp seeking
- Hybrid semantic + lexical RAG Q&A with optional LLM synthesis
- Real-time job progress via Server-Sent Events (SSE) with polling fallback
- Export summaries to TXT, PDF, and DOCX

## API Endpoints

- `GET /` health check
- `GET /health/startup` MySQL connectivity check
- `POST /process-video` upload and process video (with size & extension validation)
- `POST /process-video-url` download and process video from a URL
- `GET /video-jobs/{job_id}` get job status/result
- `GET /video-jobs/{job_id}/stream` stream real-time job updates via SSE
- `GET /video-jobs` list recent jobs
- `POST /ask-video` ask question from transcript context

## Requirements

- Python 3.10+
- Node.js 18+
- FFmpeg in PATH
- MySQL 8+ (or compatible)

Check FFmpeg:

```powershell
ffmpeg -version
```

## Local Setup

### 1. Backend

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Create or update `backend/.env` (see `backend/.env.example` for all options):

```env
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_USER=root
MYSQL_PASSWORD=
MYSQL_DATABASE=ai_video_summarizer
MYSQL_TABLE=video_jobs
DB_POOL_SIZE=5

ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174
ALLOWED_ORIGIN_REGEX=^https?://(localhost|127\.0\.0\.1)(:\d+)?$

ASYNC_VIDEO_PROCESSING=true
VIDEO_PROCESSING_WORKERS=2
MAX_UPLOAD_SIZE_MB=250
ALLOWED_VIDEO_EXTENSIONS=.mp4,.mov,.avi,.mkv,.webm,.m4v
CLEANUP_TEMP_FILES=true

TRANSCRIBE_BACKEND=auto
FASTER_WHISPER_COMPUTE_TYPE=int8
WHISPER_MODEL=base
WHISPER_ENGLISH_MODEL=base.en
WHISPER_BEAM_SIZE=1
WHISPER_BEST_OF=1
WHISPER_AUTO_LANGUAGE_RETRY=false

FAST_PROCESSING_MODE=true
SUMMARIZER_MODEL=sshleifer/distilbart-cnn-12-6
FAST_SUMMARY_TRIGGER_WORDS=1800
FAST_KEY_POINT_TRIGGER_SEGMENTS=40

RAG_USE_EMBEDDINGS=true
RAG_EMBEDDING_MODEL=all-MiniLM-L6-v2
RAG_LLM_API_URL=
RAG_LLM_API_KEY=
RAG_LLM_MODEL=gpt-4o-mini
```

Run backend:

```powershell
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

### 2. Frontend

```powershell
cd frontend
npm install
```

Create or update `frontend/.env`:

```env
VITE_API_URL=http://127.0.0.1:8000
```

Run frontend:

```powershell
npm run dev
```

## Testing & CI

Run backend unit/API tests:

```powershell
cd backend
pytest tests -v
```

Run frontend lint and production build:

```powershell
cd frontend
npm run lint
npm run build
```

## Production Notes

- Use managed MySQL in production.
- Keep `ASYNC_VIDEO_PROCESSING=true`.
- Restrict `ALLOWED_ORIGINS` to exact frontend domains.
- Tune `VIDEO_PROCESSING_WORKERS` based on CPU/RAM.

## Troubleshooting

- `WinError 10048`: port already in use. Kill old uvicorn process or use a different port.
- CORS errors: verify `ALLOWED_ORIGINS` contains exact frontend origin.
- Slow processing: keep `FAST_PROCESSING_MODE=true` and disable diarization when not needed.
