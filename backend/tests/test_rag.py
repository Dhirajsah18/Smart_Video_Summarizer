import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from utils.rag import answer_question_from_transcript, generate_suggested_questions


SAMPLE_SEGMENTS = [
    {
        "start": 0.0,
        "end": 18.0,
        "text": "Welcome to this tutorial on FastAPI and React architecture for full-stack AI apps.",
    },
    {
        "start": 18.0,
        "end": 42.0,
        "text": "FastAPI handles asynchronous video uploads using background workers and MySQL job tracking.",
    },
    {
        "start": 42.0,
        "end": 70.0,
        "text": "For transcription, Whisper converts speech to timestamped text segments with Hinglish support.",
    },
]


def test_answer_question_grounded(monkeypatch):
    monkeypatch.setattr("utils.rag._semantic_chunk_scores", lambda q, c: None)
    result = answer_question_from_transcript(
        "How does FastAPI handle video uploads?",
        " ".join(s["text"] for s in SAMPLE_SEGMENTS),
        SAMPLE_SEGMENTS,
    )
    assert result["grounded"] is True
    assert result["retrieval_mode"] == "lexical"
    assert result["generation_mode"] == "extractive"
    assert "FastAPI" in result["answer"]
    assert len(result["sources"]) >= 1


def test_answer_question_insufficient_evidence(monkeypatch):
    monkeypatch.setattr("utils.rag._semantic_chunk_scores", lambda q, c: None)
    result = answer_question_from_transcript(
        "What is the recipe for chocolate cake?",
        " ".join(s["text"] for s in SAMPLE_SEGMENTS),
        SAMPLE_SEGMENTS,
    )
    assert result["grounded"] is False
    assert result["confidence"] == "low"
    assert result["sources"] == []


def test_generate_suggested_questions():
    questions = generate_suggested_questions(
        "FastAPI and Whisper process video uploads asynchronously.",
        SAMPLE_SEGMENTS,
        max_questions=3,
    )
    assert len(questions) >= 1
    assert all(isinstance(q, str) and q.endswith("?") for q in questions)
