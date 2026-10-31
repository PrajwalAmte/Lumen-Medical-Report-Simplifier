import { useEffect, useRef, useState } from 'react';
import { getStatus, isTransientError } from '../api/lumenApi';
import { API_CONFIG } from '../config/constants';
import { jobSession } from '../lib/jobSession';
import type { StatusResponse } from '../types';

const MESSAGES = {
  tooSlow:
    'This is taking much longer than usual. Please try uploading again — sending only the pages with your results can help.',
  failed: "We couldn't analyse this document. Please try uploading it again.",
  notFound: "We couldn't find this analysis. It may have expired — please upload your report again.",
  lostContact: 'We lost contact with the server for too long. Please refresh the page to check again.',
  unreachable: "Can't reach Lumen right now. Please refresh to try again.",
};

interface JobStatusState {
  status: StatusResponse | null;
  error: string | null;
  elapsedSec: number;
  stop: () => void;
}

/**
 * Polls /status until the job completes (then calls onCompleted) or fails.
 *
 * Transient problems (network, 429, 5xx) are retried; permanent ones (404/410)
 * and the overall timeout stop polling with a plain-language error.
 */
export function useJobStatus(jobId: string | undefined, onCompleted: () => void): JobStatusState {
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [elapsedSec, setElapsedSec] = useState(0);
  const stopRef = useRef<() => void>(() => {});
  const onCompletedRef = useRef(onCompleted);
  onCompletedRef.current = onCompleted;

  useEffect(() => {
    if (!jobId) return;

    let active = true;
    let consecutiveFailures = 0;
    const startedAt = Date.now();
    let lastSuccessAt = startedAt;

    const stop = () => {
      active = false;
      clearInterval(pollTimer);
      clearInterval(clockTimer);
    };
    const fail = (message: string) => {
      stop();
      // Forget the job so the upload page doesn't offer to "resume" a dead analysis.
      jobSession.clear();
      setError(message);
    };

    const poll = async () => {
      if (!active) return;
      if (Date.now() - startedAt > API_CONFIG.OVERALL_TIMEOUT_MS) return fail(MESSAGES.tooSlow);

      try {
        const response = await getStatus(jobId);
        if (!active) return;
        setStatus(response);
        consecutiveFailures = 0;
        lastSuccessAt = Date.now();

        if (response.status === 'completed') {
          stop();
          onCompletedRef.current();
        } else if (response.status === 'failed') {
          fail(response.error_message || MESSAGES.failed);
        }
      } catch (err) {
        if (!active) return;
        if (!isTransientError(err)) {
          const code = (err as { statusCode?: number }).statusCode;
          return fail(code === 404 ? MESSAGES.notFound : err instanceof Error ? err.message : MESSAGES.failed);
        }
        consecutiveFailures += 1;
        if (consecutiveFailures >= API_CONFIG.MAX_POLL_FAILURES) {
          fail(err instanceof Error ? err.message : MESSAGES.unreachable);
        } else if (Date.now() - lastSuccessAt > API_CONFIG.POLLING_TIMEOUT_MS) {
          fail(MESSAGES.lostContact);
        }
      }
    };

    const pollTimer = setInterval(poll, API_CONFIG.POLLING_INTERVAL_MS);
    const clockTimer = setInterval(() => setElapsedSec(Math.floor((Date.now() - startedAt) / 1000)), 1000);
    stopRef.current = stop;
    poll();

    return stop;
  }, [jobId]);

  return { status, error, elapsedSec, stop: () => stopRef.current() };
}
