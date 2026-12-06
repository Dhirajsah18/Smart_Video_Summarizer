import React, { useCallback, useEffect, useRef, useState } from "react";
import api from "./api";
import AppHeader from "./components/AppHeader";
import UploadSection from "./components/UploadSection";
import ResultsSection from "./components/ResultsSection";
import { useVideoJob } from "./hooks/useVideoJob";
import {
  downloadSummaryDocx,
  downloadSummaryPdf,
  downloadSummaryTxt,
} from "./utils/exportSummary";

const apiBaseUrl =
  import.meta.env.VITE_API_URL ||
  "http://127.0.0.1:8000";

function buildNetworkErrorMessage(error) {
  const code = error?.code || "";
  const message = String(error?.message || "");
  const requestPath = error?.config?.url || "";
  const requestTarget = requestPath
    ? requestPath.startsWith("http")
      ? requestPath
      : `${apiBaseUrl}${requestPath.startsWith("/") ? "" : "/"}${requestPath}`
    : apiBaseUrl;

  if (code === "ECONNABORTED" || /timeout/i.test(message)) {
    return `Request timed out while contacting ${requestTarget}. Backend may still be processing. Try again or check backend logs.`;
  }

  if (code === "ERR_NETWORK" || message === "Network Error") {
    return `Could not reach backend at ${apiBaseUrl}. Confirm the backend is running and reachable from ${window.location.origin}.`;
  }

  return `Network/CORS error while calling ${requestTarget}. Backend may be down, blocked by CORS, or API URL is wrong. Current API URL: ${apiBaseUrl}`;
}

const processingStages = [
  { key: "uploading", label: "Preparing Video" },
  { key: "moderating", label: "Checking Content Safety" },
  { key: "extracting", label: "Extracting Audio" },
  { key: "transcribing", label: "Transcribing Speech" },
  { key: "summarizing", label: "Generating Summary" },
];

const stageLabelMap = {
  queued: "Preparing video",
  uploading: "Uploading video",
  downloading: "Downloading video from URL",
  moderating: "Checking content safety",
  extracting: "Extracting audio",
  transcribing: "Transcribing speech",
  summarizing: "Generating summary",
  completed: "Summary ready",
  failed: "Processing failed",
  download_failed: "Video URL download failed",
  moderation_rejected: "Content blocked by moderation",
  moderation_error: "Moderation service error",
  moderation_config_error: "Moderation misconfigured",
  video_invalid: "Invalid video file",
  ffmpeg_missing: "FFmpeg missing",
  audio_extraction_failed: "Audio extraction failed",
  processing_failed: "Processing failed",
};

const stageToProgressStage = {
  queued: "uploading",
  uploading: "uploading",
  downloading: "uploading",
  download_failed: "uploading",
  moderating: "moderating",
  extracting: "extracting",
  transcribing: "transcribing",
  summarizing: "summarizing",
  completed: "summarizing",
  failed: "summarizing",
  moderation_rejected: "moderating",
  moderation_error: "moderating",
  moderation_config_error: "moderating",
  video_invalid: "extracting",
  ffmpeg_missing: "extracting",
  audio_extraction_failed: "extracting",
  processing_failed: "summarizing",
};

export default function App() {
  const uploadBoxRef = useRef(null);
  const videoUploadRef = useRef(null);
  const videoPlayerRef = useRef(null);
  const progressIntervalRef = useRef(null);

  const [inputMode, setInputMode] = useState("file");
  const [videoUrl, setVideoUrl] = useState("");
  const [file, setFile] = useState(null);
  const [fileName, setFileName] = useState("No file selected");
  const [previewURL, setPreviewURL] = useState(null);

  const [showResults, setShowResults] = useState(false);
  const [summaryHTML, setSummaryHTML] = useState(null);
  const [transcriptText, setTranscriptText] = useState("");
  const [transcriptSegments, setTranscriptSegments] = useState([]);
  const [timeKeyPoints, setTimeKeyPoints] = useState([]);
  const [suggestedQuestions, setSuggestedQuestions] = useState([]);
  const [questionInput, setQuestionInput] = useState("");
  const [qaAnswer, setQaAnswer] = useState("");
  const [qaSources, setQaSources] = useState([]);
  const [qaError, setQaError] = useState("");
  const [loadingQA, setLoadingQA] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [summaryLength, setSummaryLength] = useState("medium");
  const [summaryStyle, setSummaryStyle] = useState("general");
  const [outputLanguage, setOutputLanguage] = useState("english");
  const [sourceLanguage, setSourceLanguage] = useState("auto");
  const [includeKeyPoints, setIncludeKeyPoints] = useState(true);
  const [includeSpeakerDiarization, setIncludeSpeakerDiarization] = useState(false);
  const [speakerDiarization, setSpeakerDiarization] = useState({
    enabled: false,
    method: null,
    available: false,
    warning: null,
    speakers: [],
  });
  const [loadingSummarize, setLoadingSummarize] = useState(false);
  const [progressPercent, setProgressPercent] = useState(0);
  const [progressStep, setProgressStep] = useState("Waiting to start");
  const [progressStage, setProgressStage] = useState("uploading");

  const stopProgressSimulation = useCallback(() => {
    if (progressIntervalRef.current) {
      clearInterval(progressIntervalRef.current);
      progressIntervalRef.current = null;
    }
  }, []);

  const applyProcessingResult = useCallback((data) => {
    if (data?.filename && inputMode === "url") {
      setFileName(data.filename);
    }
    setSummaryHTML(data.summary || "No summary returned from server.");
    setTranscriptText(data.transcript_text || "");
    setTranscriptSegments(Array.isArray(data.transcript_segments) ? data.transcript_segments : []);
    setTimeKeyPoints(Array.isArray(data.time_key_points) ? data.time_key_points : []);
    setSuggestedQuestions(Array.isArray(data.suggested_questions) ? data.suggested_questions : []);
    setSpeakerDiarization(
      data.speaker_diarization || {
        enabled: false,
        method: null,
        available: false,
        warning: null,
        speakers: [],
      }
    );
  }, [inputMode]);

  const applyJobProgress = useCallback((job) => {
    const stage = String(job?.stage || job?.status || "").toLowerCase();
    const progressValue = Number(job?.progress);
    const safeProgress = Number.isFinite(progressValue) ? Math.max(0, Math.min(100, progressValue)) : null;
    const mappedStage = stageToProgressStage[stage] || "uploading";
    const label = stageLabelMap[stage] || stageLabelMap[mappedStage] || "Processing video";

    if (safeProgress !== null) {
      setProgressPercent(safeProgress);
    }
    setProgressStage(mappedStage);
    setProgressStep(label);
  }, []);

  const handleJobCompleted = useCallback(
    (job) => {
      stopProgressSimulation();
      applyProcessingResult(job.result || job);
      setProgressPercent(100);
      setProgressStage("summarizing");
      setProgressStep("Summary ready");
      setLoadingSummarize(false);
    },
    [applyProcessingResult, stopProgressSimulation]
  );

  const handleJobFailed = useCallback(
    (message) => {
      stopProgressSimulation();
      setErrorMessage(message || "Processing failed.");
      setLoadingSummarize(false);
    },
    [stopProgressSimulation]
  );

  const handleJobWaiting = useCallback(() => {
    setProgressStep("Waiting for job status update");
  }, []);

  const { activeJobIdRef, startJobTracking, stopJobTracking } = useVideoJob({
    apiBaseUrl,
    onProgress: applyJobProgress,
    onCompleted: handleJobCompleted,
    onFailed: handleJobFailed,
    onWaiting: handleJobWaiting,
  });

  useEffect(() => {
    const prev = previewURL;
    return () => {
      if (prev) {
        try {
          URL.revokeObjectURL(prev);
        } catch (e) {
          console.error("Error revoking object URL:", e);
        }
      }
    };
  }, [previewURL]);

  useEffect(() => {
    return () => {
      stopProgressSimulation();
    };
  }, [stopProgressSimulation]);

  function handleBrowseClick() {
    videoUploadRef.current && videoUploadRef.current.click();
  }

  function onFileChange(e) {
    if (e.target.files && e.target.files.length > 0) {
      handleFile(e.target.files[0]);
    }
  }

  function handleFile(selectedFile) {
    if (selectedFile && selectedFile.type && selectedFile.type.startsWith("video/")) {
      if (selectedFile.size === 0) {
        setFile(null);
        setFileName("Selected file is empty. Please choose another video.");
        setErrorMessage("Selected file is empty. Please choose another video.");
        return;
      }

      if (previewURL) {
        try {
          URL.revokeObjectURL(previewURL);
        } catch (e) {
          console.error("Error revoking object URL:", e);
        }
      }

      setFile(selectedFile);
      setFileName(selectedFile.name);
      setErrorMessage("");
      setPreviewURL(URL.createObjectURL(selectedFile));
    } else {
      setFile(null);
      setFileName("Please select a valid video file.");
      setErrorMessage("Please select a valid video file.");
      if (previewURL) {
        try {
          URL.revokeObjectURL(previewURL);
        } catch (e) {
          console.error("Error revoking object URL:", e);
        }
        setPreviewURL(null);
      }
    }
  }

  function onDragOver(e) {
    e.preventDefault();
    uploadBoxRef.current?.classList.add("border-amber-500", "bg-amber-50");
  }

  function onDragLeave() {
    uploadBoxRef.current?.classList.remove("border-amber-500", "bg-amber-50");
  }

  function onDrop(e) {
    e.preventDefault();
    uploadBoxRef.current?.classList.remove("border-amber-500", "bg-amber-50");
    const files = e.dataTransfer.files;
    if (files.length > 0) {
      handleFile(files[0]);
    }
  }

  function updateProgressByPercent(nextPercent) {
    const safePercent = Math.max(0, Math.min(99, nextPercent));
    setProgressPercent(safePercent);
    if (safePercent < 20) {
      setProgressStage("uploading");
      setProgressStep("Uploading video");
    } else if (safePercent < 35) {
      setProgressStage("moderating");
      setProgressStep("Checking content safety");
    } else if (safePercent < 55) {
      setProgressStage("extracting");
      setProgressStep("Extracting audio");
    } else if (safePercent < 80) {
      setProgressStage("transcribing");
      setProgressStep("Transcribing speech");
    } else {
      setProgressStage("summarizing");
      setProgressStep("Summarizing content");
    }
  }

  function startProgressSimulation() {
    stopProgressSimulation();
    progressIntervalRef.current = setInterval(() => {
      setProgressPercent((prev) => {
        let increment = 0.6;
        if (prev < 20) increment = 1.5;
        else if (prev < 35) increment = 1.0;
        else if (prev < 55) increment = 1.1;
        else if (prev < 80) increment = 0.8;
        else if (prev >= 94) increment = 0;

        const next = Math.min(94, prev + increment);
        updateProgressByPercent(next);
        return next;
      });
    }, 400);
  }

  function handleReset() {
    stopProgressSimulation();
    stopJobTracking();
    activeJobIdRef.current = null;
    setShowResults(false);
    setLoadingSummarize(false);
    setErrorMessage("");
  }

  const handleSummarizeAPI = async () => {
    if (inputMode === "file" && !file) {
      alert("Please upload a video file");
      return;
    }
    if (inputMode === "url" && !videoUrl.trim()) {
      alert("Please enter a video URL");
      return;
    }

    if (inputMode === "url" && previewURL) {
      try {
        URL.revokeObjectURL(previewURL);
      } catch {
        // ignore
      }
      setPreviewURL(null);
      setFileName(videoUrl.trim());
    }

    setShowResults(true);
    setLoadingSummarize(true);
    setErrorMessage("");
    setSummaryHTML(null);
    setTranscriptText("");
    setTranscriptSegments([]);
    setTimeKeyPoints([]);
    setSuggestedQuestions([]);
    setSpeakerDiarization({
      enabled: false,
      method: null,
      available: false,
      warning: null,
      speakers: [],
    });
    setQuestionInput("");
    setQaAnswer("");
    setQaSources([]);
    setQaError("");
    setProgressPercent(5);
    setProgressStage("uploading");
    setProgressStep(inputMode === "url" ? "Downloading video from URL" : "Uploading video");
    startProgressSimulation();
    stopJobTracking();
    activeJobIdRef.current = null;

    let keepLoading = false;

    try {
      let res;
      if (inputMode === "url") {
        res = await api.post(
          "/process-video-url",
          {
            url: videoUrl.trim(),
            summary_length: summaryLength,
            summary_style: summaryStyle,
            transcription_task: outputLanguage === "english" ? "translate" : "transcribe",
            source_language: sourceLanguage,
            include_key_points: includeKeyPoints,
            include_speaker_diarization: includeSpeakerDiarization,
          },
          { timeout: 10 * 60 * 1000 }
        );
      } else {
        const formData = new FormData();
        formData.append("file", file);
        formData.append("summary_length", summaryLength);
        formData.append("summary_style", summaryStyle);
        formData.append("output_language", outputLanguage);
        formData.append("transcription_task", outputLanguage === "english" ? "translate" : "transcribe");
        formData.append("source_language", sourceLanguage);
        formData.append("include_key_points", String(includeKeyPoints));
        formData.append("include_speaker_diarization", String(includeSpeakerDiarization));

        res = await api.post("/process-video", formData, {
          headers: { "Content-Type": "multipart/form-data" },
          timeout: 10 * 60 * 1000,
          onUploadProgress: (event) => {
            if (!event?.total) return;
            const uploadedPercent = Math.round((event.loaded * 100) / event.total);
            const scaledPercent = Math.min(18, 5 + uploadedPercent * 0.13);
            setProgressPercent((prev) => {
              const next = Math.max(prev, scaledPercent);
              updateProgressByPercent(next);
              return next;
            });
          },
        });
      }

      const data = res.data || {};
      if (data?.job_id || res.status === 202 || String(data?.status || "").toLowerCase() === "queued") {
        const jobId = data.job_id;
        if (!jobId) {
          throw new Error("Backend accepted the job but did not return a job id.");
        }

        keepLoading = true;
        stopProgressSimulation();
        applyJobProgress(data);
        startJobTracking(jobId);
      } else {
        applyProcessingResult(data);
        stopProgressSimulation();
        setProgressPercent(100);
        setProgressStage("summarizing");
        setProgressStep("Summary ready");
      }
    } catch (e) {
      stopProgressSimulation();
      stopJobTracking();
      const backendPayload = e?.response?.data;
      const status = e?.response?.status;
      const backendDetail = backendPayload?.detail;

      if (typeof backendDetail === "string" && backendDetail.trim()) {
        setErrorMessage(backendDetail);
      } else if (backendDetail) {
        setErrorMessage(`Backend error: ${JSON.stringify(backendDetail)}`);
      } else if (status) {
        setErrorMessage(`Request failed with status ${status}. Check backend logs for details.`);
      } else {
        setErrorMessage(buildNetworkErrorMessage(e));
      }
      console.error("Summarize API error:", e);
    } finally {
      if (!keepLoading) {
        setLoadingSummarize(false);
      }
    }
  };

  async function onSummarizeClick() {
    await handleSummarizeAPI();
  }

  async function askVideoQuestion(nextQuestion) {
    const askedQuestion = (nextQuestion ?? questionInput).trim();
    if (!askedQuestion) {
      setQaError("Enter a question about the video.");
      return;
    }

    setQaError("");
    setQaAnswer("");
    setQaSources([]);
    setLoadingQA(true);

    try {
      const res = await api.post("/ask-video", {
        question: askedQuestion,
        transcript_text: transcriptText,
        transcript_segments: transcriptSegments,
      });

      const data = res.data || {};
      setQuestionInput(askedQuestion);
      setQaAnswer(data.answer || "");
      setQaSources(Array.isArray(data.sources) ? data.sources : []);
    } catch (e) {
      const backendDetail = e?.response?.data?.detail;
      setQaError(
        typeof backendDetail === "string" && backendDetail.trim()
          ? backendDetail
          : "Could not answer that question from the transcript."
      );
    } finally {
      setLoadingQA(false);
    }
  }

  function seekVideoTo(seconds) {
    const video = videoPlayerRef.current;
    const time = Number(seconds);

    if (!video || !Number.isFinite(time)) {
      return;
    }

    const hasDuration = Number.isFinite(video.duration) && video.duration > 0;
    const safeTime = hasDuration ? Math.min(Math.max(0, time), Math.max(0, video.duration - 0.25)) : Math.max(0, time);

    video.currentTime = safeTime;
    video.play().catch(() => {});
  }

  return (
    <div className="container mx-auto px-4 py-6 md:px-8 md:py-10 max-w-7xl min-h-screen">
      <AppHeader />

      <main id="main-content">
        {!showResults && (
          <UploadSection
            uploadBoxRef={uploadBoxRef}
            videoUploadRef={videoUploadRef}
            inputMode={inputMode}
            setInputMode={setInputMode}
            videoUrl={videoUrl}
            setVideoUrl={setVideoUrl}
            fileName={fileName}
            summaryLength={summaryLength}
            setSummaryLength={setSummaryLength}
            summaryStyle={summaryStyle}
            setSummaryStyle={setSummaryStyle}
            outputLanguage={outputLanguage}
            setOutputLanguage={setOutputLanguage}
            sourceLanguage={sourceLanguage}
            setSourceLanguage={setSourceLanguage}
            includeKeyPoints={includeKeyPoints}
            setIncludeKeyPoints={setIncludeKeyPoints}
            includeSpeakerDiarization={includeSpeakerDiarization}
            setIncludeSpeakerDiarization={setIncludeSpeakerDiarization}
            file={file}
            handleBrowseClick={handleBrowseClick}
            onDragOver={onDragOver}
            onDragLeave={onDragLeave}
            onDrop={onDrop}
            onFileChange={onFileChange}
            onSummarizeClick={onSummarizeClick}
          />
        )}

        {showResults && (
          <ResultsSection
            videoPlayerRef={videoPlayerRef}
            previewURL={previewURL}
            errorMessage={errorMessage}
            loadingSummarize={loadingSummarize}
            progressStep={progressStep}
            progressPercent={progressPercent}
            processingStages={processingStages}
            progressStage={progressStage}
            summaryHTML={summaryHTML}
            handleDownloadTxt={() =>
              downloadSummaryTxt({ fileName, summaryHTML, timeKeyPoints, qaAnswer, transcriptText })
            }
            handleDownloadPdf={() =>
              downloadSummaryPdf({ fileName, summaryHTML, timeKeyPoints, qaAnswer, transcriptText })
            }
            handleDownloadDocx={() =>
              downloadSummaryDocx({ fileName, summaryHTML, timeKeyPoints, qaAnswer, transcriptText })
            }
            suggestedQuestions={suggestedQuestions}
            askVideoQuestion={askVideoQuestion}
            questionInput={questionInput}
            setQuestionInput={setQuestionInput}
            loadingQA={loadingQA}
            transcriptSegments={transcriptSegments}
            qaError={qaError}
            qaAnswer={qaAnswer}
            qaSources={qaSources}
            seekVideoTo={seekVideoTo}
            includeKeyPoints={includeKeyPoints}
            timeKeyPoints={timeKeyPoints}
            speakerDiarization={speakerDiarization}
            onReset={handleReset}
          />
        )}
      </main>
    </div>
  );
}
