export const API_CONFIG = {
  BASE_URL: import.meta.env.VITE_API_URL || '/api',
  API_KEY: import.meta.env.VITE_API_KEY || '',
  POLLING_INTERVAL_MS: 2000,
  POLLING_TIMEOUT_MS: 300000,
  // Give up waiting on a single analysis after this long (backend caps a job at 5 min).
  OVERALL_TIMEOUT_MS: 360000,
  // Consecutive transient status-check failures tolerated before giving up.
  MAX_POLL_FAILURES: 15,
  FILE_VALIDATION: {
    MAX_SIZE_MB: 10,
    ALLOWED_TYPES: ['application/pdf', 'image/jpeg', 'image/png'],
    ALLOWED_EXTENSIONS: ['.pdf', '.jpg', '.jpeg', '.png'],
  },
  STORAGE_KEYS: {
    CURRENT_JOB_ID: 'lumen_current_job_id',
    JOB_START_TIME: 'lumen_job_start_time',
  },
} as const;
