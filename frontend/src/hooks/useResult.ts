import { useCallback, useEffect, useState } from 'react';
import { getResult, isTransientError } from '../api/lumenApi';
import { jobSession } from '../lib/jobSession';
import type { ResultResponse } from '../types';

const MAX_RETRIES = 3;
const RETRY_BASE_MS = 1000;

type ResultState =
  | { kind: 'loading' }
  | { kind: 'ready'; result: ResultResponse }
  | { kind: 'error'; message: string }
  | { kind: 'not-ready' };

/** Fetches a finished result, retrying transient failures with linear backoff. */
export function useResult(jobId: string | undefined) {
  const [state, setState] = useState<ResultState>({ kind: 'loading' });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!jobId) return;
    let active = true;
    let retries = 0;
    let retryTimer: ReturnType<typeof setTimeout>;

    const load = async () => {
      try {
        const result = await getResult(jobId);
        if (!active) return;
        jobSession.clear();
        setState({ kind: 'ready', result });
      } catch (err) {
        if (!active) return;
        if ((err as { statusCode?: number }).statusCode === 202) {
          setState({ kind: 'not-ready' });
        } else if (isTransientError(err) && retries < MAX_RETRIES) {
          retries += 1;
          retryTimer = setTimeout(load, RETRY_BASE_MS * retries);
        } else {
          setState({ kind: 'error', message: err instanceof Error ? err.message : 'Failed to fetch results' });
        }
      }
    };

    setState({ kind: 'loading' });
    load();
    return () => {
      active = false;
      clearTimeout(retryTimer);
    };
  }, [jobId, attempt]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  return { state, retry };
}
