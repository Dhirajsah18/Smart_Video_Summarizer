from pydantic import BaseModel, Field


class VideoQuestionRequest(BaseModel):
    question: str
    transcript_text: str = ""
    transcript_segments: list[dict] = Field(default_factory=list)


class VideoUrlRequest(BaseModel):
    url: str
    summary_length: str = "medium"
    summary_style: str = "general"
    transcription_task: str = "translate"
    source_language: str = "auto"
    include_key_points: bool = True
    include_speaker_diarization: bool = False
