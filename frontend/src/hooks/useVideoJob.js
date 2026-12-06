import { useCallback, useEffect, useRef } from "react";
import api from "../api";

export function useVideoJob({
  apiBaseUrl,
  onProgress,
  onCompleted,
  onFailed,
  onWaiting,
}) {
  const activeJobIdRef = useRef(null);
  const pollTimeoutRef = useRef(null);
  const eventSourceRef = useRef(null);

  const stopJobTracking = useCallback(() => {
    if (pollTimeoutRef.current) {
      clearTimeout(pollTimeoutRef.current);
      pollTimeoutRef.current = null;
    }
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => {
      activeJobIdRef.current = null;
      stopJobTracking();
    };
  }, [stopJobTracking]);

  const pollJobStatus = useCallback(
    async function poll(jobId) {
      if (!jobId || activeJobIdRef.current !== jobId) {
        return;
      }

      try {
        const response = await api.get(`/video-jobs/${jobId}`);
        const job = response.data || {};
        if (activeJobIdRef.current !== jobId) {
          return;
        }

        onProgress(job);
        const normalizedStatus = String(job.status || "").toLowerCase();
        if (normalizedStatus === "completed") {
          stopJobTracking();
          onCompleted(job);
          return;
        }
        if (normalizedStatus === "failed") {
          stopJobTracking();
          onFailed(job.error_message || "Processing failed.");
          return;
        }

        pollTimeoutRef.current = setTimeout(() => {
          void poll(jobId);
        }, 2500);
      } catch (error) {
        if (activeJobIdRef.current !== jobId) {
          return;
        }
        if (error?.response?.status === 404) {
          stopJobTracking();
          activeJobIdRef.current = null;
          onFailed(
            "Processing job not found on backend (404). This usually happens if the server restarted or job state was reset. Please process the video again."
          );
          return;
        }

        onWaiting?.();
        pollTimeoutRef.current = setTimeout(() => {
          void poll(jobId);
        }, 4000);
      }
    },
    [onCompleted, onFailed, onProgress, onWaiting, stopJobTracking]
  );

  const startJobTracking = useCallback(
    (jobId) => {
      stopJobTracking();
      activeJobIdRef.current = jobId;

      if (typeof EventSource !== "undefined") {
        const streamUrl = `${apiBaseUrl.replace(/\/+$/, "")}/video-jobs/${jobId}/stream`;
        try {
          const source = new EventSource(streamUrl);
          eventSourceRef.current = source;

          source.onmessage = (event) => {
            if (activeJobIdRef.current !== jobId) {
              source.close();
              return;
            }
            try {
              const job = JSON.parse(event.data);
              onProgress(job);
              const normalizedStatus = String(job.status || "").toLowerCase();
              if (normalizedStatus === "completed") {
                stopJobTracking();
                onCompleted(job);
              } else if (normalizedStatus === "failed") {
                stopJobTracking();
                onFailed(job.error_message || "Processing failed.");
              }
            } catch {
              // Ignore malformed SSE frames.
            }
          };

          source.onerror = () => {
            if (eventSourceRef.current === source) {
              source.close();
              eventSourceRef.current = null;
            }
            if (activeJobIdRef.current === jobId) {
              void pollJobStatus(jobId);
            }
          };
          return;
        } catch {
          // Fall back to polling below.
        }
      }

      void pollJobStatus(jobId);
    },
    [apiBaseUrl, onCompleted, onFailed, onProgress, pollJobStatus, stopJobTracking]
  );

  return {
    activeJobIdRef,
    startJobTracking,
    stopJobTracking,
  };
}
