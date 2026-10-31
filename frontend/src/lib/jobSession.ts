import { API_CONFIG } from '../config/constants';

const { CURRENT_JOB_ID, JOB_START_TIME } = API_CONFIG.STORAGE_KEYS;

export interface ActiveJob {
  jobId: string;
  ageMs: number;
}

/** The analysis this tab started, so a refresh or return visit can resume it. */
export const jobSession = {
  save(jobId: string) {
    sessionStorage.setItem(CURRENT_JOB_ID, jobId);
    sessionStorage.setItem(JOB_START_TIME, new Date().toISOString());
  },

  clear() {
    sessionStorage.removeItem(CURRENT_JOB_ID);
    sessionStorage.removeItem(JOB_START_TIME);
  },

  get(): ActiveJob | null {
    const jobId = sessionStorage.getItem(CURRENT_JOB_ID);
    const startedAt = sessionStorage.getItem(JOB_START_TIME);
    if (!jobId || !startedAt) return null;
    return { jobId, ageMs: Date.now() - new Date(startedAt).getTime() };
  },
};
