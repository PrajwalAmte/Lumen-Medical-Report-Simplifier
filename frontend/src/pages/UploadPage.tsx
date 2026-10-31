import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AlertCircle, CheckCircle, Info } from 'lucide-react';
import { uploadFile } from '../api/lumenApi';
import { BrandHeader } from '../components/BrandHeader';
import { FileUploader } from '../components/FileUploader';
import { API_CONFIG } from '../config/constants';
import { jobSession } from '../lib/jobSession';

const STEPS: [string, string][] = [
  ['Upload', 'your medical report or prescription'],
  ['Wait', 'while we read the values and check them'],
  ['Get', 'simple explanations to discuss with your doctor'],
];

const SUPPORTED = ['Blood test reports', 'Medical prescriptions', 'Diagnostic results', 'Imaging reports'];

export const UploadPage: React.FC = () => {
  const navigate = useNavigate();
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Offer to resume an analysis this tab started recently.
  useEffect(() => {
    const active = jobSession.get();
    if (!active) return;
    if (active.ageMs > API_CONFIG.OVERALL_TIMEOUT_MS) {
      jobSession.clear();
      return;
    }
    const resume = window.confirm(
      `You have an analysis in progress from ${Math.floor(active.ageMs / 1000)} seconds ago.\n\nWould you like to see its status?`
    );
    if (resume) navigate(`/processing/${active.jobId}`);
    else jobSession.clear();
  }, [navigate]);

  const handleFileSelect = async (file: File, context: 'report' | 'prescription' | 'auto') => {
    setIsLoading(true);
    setError(null);
    try {
      const { job_id } = await uploadFile(file, 'en-IN', context);
      jobSession.save(job_id);
      navigate(`/processing/${job_id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to upload file');
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-blue-50 via-white to-indigo-50">
      <BrandHeader tagline="Understand your medical reports in simple language" />

      <main className="max-w-7xl mx-auto px-4 py-12 sm:px-6 lg:px-8">
        <div className="grid md:grid-cols-2 gap-12 items-center">
          <section>
            <h2 className="text-2xl font-bold text-gray-900 mb-6">Upload Your Report</h2>
            <FileUploader onFileSelect={handleFileSelect} isLoading={isLoading} />
            {error && (
              <div className="mt-6 p-4 bg-red-50 border border-red-200 rounded-lg flex gap-3" role="alert">
                <AlertCircle className="w-5 h-5 text-red-600 flex-shrink-0 mt-0.5" />
                <p className="text-sm text-red-700">{error}</p>
              </div>
            )}
          </section>

          <section className="space-y-6">
            <div className="bg-white rounded-lg p-6 border border-gray-200">
              <h3 className="text-xl font-semibold text-gray-900 mb-4">How It Works</h3>
              <ol className="space-y-3 text-gray-700">
                {STEPS.map(([verb, rest], i) => (
                  <li key={verb} className="flex gap-3">
                    <span className="flex-shrink-0 w-6 h-6 rounded-full bg-blue-600 text-white flex items-center justify-center text-sm font-semibold">
                      {i + 1}
                    </span>
                    <span>
                      <strong>{verb}</strong> {rest}
                    </span>
                  </li>
                ))}
              </ol>
            </div>

            <div className="bg-white rounded-lg p-6 border border-gray-200">
              <h3 className="text-xl font-semibold text-gray-900 mb-4">What We Support</h3>
              <ul className="space-y-2 text-gray-700">
                {SUPPORTED.map((item) => (
                  <li key={item} className="flex items-center gap-2">
                    <CheckCircle className="w-4 h-4 text-blue-600 flex-shrink-0" aria-hidden />
                    <span>{item}</span>
                  </li>
                ))}
              </ul>
            </div>

            <div className="bg-gradient-to-br from-green-50 to-emerald-50 rounded-lg p-6 border border-green-200">
              <h3 className="text-lg font-semibold text-green-900 mb-2 flex items-center gap-2">
                <Info className="w-5 h-5 text-green-900 flex-shrink-0" />
                Pro Tip
              </h3>
              <p className="text-sm text-green-800">
                The PDF from your lab gives the most accurate results. For photos, lay the page flat in good light
                and capture the whole page.
              </p>
            </div>
          </section>
        </div>
      </main>

      <footer className="border-t border-gray-200 mt-12 py-8 px-4">
        <div className="max-w-7xl mx-auto text-center text-sm text-gray-600">
          <p>
            <strong>Disclaimer:</strong> This tool provides general information only and is not a substitute for
            professional medical advice. Always consult with your doctor.
          </p>
        </div>
      </footer>
    </div>
  );
};
