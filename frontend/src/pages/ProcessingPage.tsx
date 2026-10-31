import { useEffect } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { AlertCircle, Clock, XCircle } from 'lucide-react';
import { BrandHeader } from '../components/BrandHeader';
import { ProgressBar } from '../components/ProgressBar';
import { useJobStatus } from '../hooks/useJobStatus';

export function ProcessingPage() {
  const navigate = useNavigate();
  const { jobId } = useParams<{ jobId: string }>();
  const { status, error, elapsedSec, stop } = useJobStatus(jobId, () => navigate(`/result/${jobId}`));

  useEffect(() => {
    if (!jobId) navigate('/');
  }, [jobId, navigate]);

  const handleCancel = () => {
    if (window.confirm('Cancel this analysis? The job will continue processing in the background.')) {
      stop();
      navigate('/');
    }
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-blue-50 via-white to-indigo-50">
      <BrandHeader />

      <main className="flex items-center justify-center p-4 pt-12">
        <div className="bg-white rounded-lg shadow-lg p-8 max-w-md w-full">
          <h2 className="text-2xl font-bold text-gray-900 mb-2 text-center">
            {error ? 'Analysis stopped' : 'Processing report...'}
          </h2>

          {error ? (
            <div className="bg-red-50 border border-red-200 rounded-lg p-4 flex gap-3" role="alert">
              <AlertCircle className="w-6 h-6 text-red-600 flex-shrink-0" />
              <div className="flex-1">
                <p className="font-semibold text-red-900">We couldn't finish this analysis</p>
                <p className="text-sm text-red-700 mt-1">{error}</p>
                <button
                  onClick={() => navigate('/')}
                  className="mt-4 px-4 py-2 bg-red-600 text-white rounded-lg hover:bg-red-700 transition-colors text-sm font-medium"
                >
                  Upload a file
                </button>
              </div>
            </div>
          ) : (
            <div className="space-y-6">
              <p className="text-gray-600 text-center">
                Analysing your medical document. This typically takes 20–60 seconds.
              </p>
              <ProgressBar progress={status?.progress || 0} stage={status?.stage || 'processing'} />

              {status && (
                <dl className="bg-gray-50 rounded-lg p-4 grid grid-cols-2 gap-4 text-sm">
                  <div>
                    <dt className="text-gray-600">Job ID</dt>
                    <dd className="font-mono text-xs text-gray-900 break-all">{status.job_id.slice(0, 12)}...</dd>
                  </div>
                  <div>
                    <dt className="text-gray-600">Elapsed Time</dt>
                    <dd className="font-semibold text-blue-600">{elapsedSec}s</dd>
                  </div>
                </dl>
              )}

              <div className="bg-blue-50 border border-blue-200 rounded-lg p-3 flex gap-2">
                <Clock className="w-5 h-5 text-blue-600 flex-shrink-0 mt-0.5" />
                <p className="text-sm text-blue-700">This page will open your results automatically when they're ready.</p>
              </div>

              <button
                onClick={handleCancel}
                className="w-full px-4 py-3 bg-gray-100 text-gray-700 rounded-lg hover:bg-gray-200 transition-colors font-medium flex items-center justify-center gap-2"
              >
                <XCircle className="w-5 h-5" />
                Cancel & Go Back
              </button>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
