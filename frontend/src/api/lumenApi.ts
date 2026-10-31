import axios, { AxiosInstance, AxiosError } from 'axios';
import { API_CONFIG } from '../config/constants';
import type { UploadResponse, StatusResponse, ResultResponse } from '../types';

class ApiError extends Error {
  constructor(
    public statusCode: number | null,
    public originalError: AxiosError | Error,
    message: string
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

const api: AxiosInstance = axios.create({
  baseURL: API_CONFIG.BASE_URL,
  headers: {
    'Content-Type': 'application/json',
    ...(API_CONFIG.API_KEY ? { 'X-API-Key': API_CONFIG.API_KEY } : {}),
  },
});

const friendlyMessage = (error: AxiosError): string => {
  const detail = (error.response?.data as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (!error.response) {
    return "Can't reach Lumen right now. Please check your internet connection and try again.";
  }
  if (error.response.status === 429) return 'Too many requests — please wait a minute and try again.';
  if (error.response.status >= 500) return 'Lumen is having trouble right now. Please try again in a few minutes.';
  return 'Something went wrong. Please try again.';
};

api.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    const statusCode = error.response?.status || null;
    throw new ApiError(statusCode, error, friendlyMessage(error));
  }
);

/** Errors worth retrying: network failures, rate limiting, server errors, "not ready yet". */
export const isTransientError = (err: unknown): boolean => {
  const code = (err as ApiError)?.statusCode ?? null;
  return code === null || code === 202 || code === 429 || code >= 500;
};

export { ApiError };

export const uploadFile = async (
  file: File,
  locale: string = 'en-IN',
  context: 'report' | 'prescription' | 'auto' = 'auto'
): Promise<UploadResponse> => {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('locale', locale);
  formData.append('context', context);

  const response = await api.post<UploadResponse>('/upload', formData, {
    headers: {
      'Content-Type': 'multipart/form-data',
    },
  });

  return response.data;
};

export const getStatus = async (jobId: string): Promise<StatusResponse> => {
  const response = await api.get<StatusResponse>(`/status/${jobId}`);
  return response.data;
};

export const getResult = async (jobId: string): Promise<ResultResponse> => {
  const response = await api.get<ResultResponse>(`/result/${jobId}`);
  // The API answers 202 while the job is still running — that is not a result.
  if (response.status === 202) {
    throw new ApiError(202, new Error('not ready'), 'Your report is still being analysed.');
  }
  return response.data;
};

export default api;
