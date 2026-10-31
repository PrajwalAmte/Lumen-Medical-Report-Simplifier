import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  CheckCircle,
  Download,
  Pill,
  Target,
  Upload,
  type LucideIcon,
} from 'lucide-react';
import { AbnormalValuesTab } from '../components/AbnormalValuesTab';
import { MedicinesTab } from '../components/MedicinesTab';
import { NextStepsTab } from '../components/NextStepsTab';
import { NormalValuesTab } from '../components/NormalValuesTab';
import { ProcessingDetails } from '../components/ProcessingDetails';
import { SummaryTab } from '../components/SummaryTab';
import { UrgencyCard } from '../components/UrgencyCard';
import { ExtractionWarnings } from '../components/ValueNotes';
import { useResult } from '../hooks/useResult';
import type { ResultResponse } from '../types';

type TabId = 'overview' | 'abnormal' | 'normal' | 'medicines' | 'actions';

interface Tab {
  id: TabId;
  label: string;
  icon: LucideIcon;
  badge: (result: ResultResponse) => number;
  render: (result: ResultResponse) => React.ReactNode;
}

const TABS: Tab[] = [
  { id: 'overview', label: 'Overview', icon: Activity, badge: () => 0, render: (r) => <SummaryTab result={r} /> },
  {
    id: 'abnormal', label: 'Abnormal Values', icon: AlertTriangle,
    badge: (r) => r.abnormal_values.length, render: (r) => <AbnormalValuesTab values={r.abnormal_values} />,
  },
  {
    id: 'normal', label: 'Normal Values', icon: CheckCircle,
    badge: (r) => r.normal_values.length, render: (r) => <NormalValuesTab values={r.normal_values} />,
  },
  {
    id: 'medicines', label: 'Medicines', icon: Pill,
    badge: (r) => r.medicines.length, render: (r) => <MedicinesTab medicines={r.medicines} />,
  },
  { id: 'actions', label: 'Action Plan', icon: Target, badge: () => 0, render: (r) => <NextStepsTab result={r} /> },
];

const downloadJson = (result: ResultResponse) => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `lumen-result-${result.job_id}.json`;
  link.click();
  URL.revokeObjectURL(url);
};

export const ResultPage: React.FC = () => {
  const navigate = useNavigate();
  const { jobId } = useParams<{ jobId: string }>();
  const { state, retry } = useResult(jobId);
  const [activeTab, setActiveTab] = useState<TabId>('overview');

  useEffect(() => {
    if (!jobId) navigate('/');
    // Opened the result link before processing finished — show progress instead.
    else if (state.kind === 'not-ready') navigate(`/processing/${jobId}`, { replace: true });
  }, [jobId, state.kind, navigate]);

  if (state.kind === 'loading' || state.kind === 'not-ready') {
    return (
      <div className="min-h-screen bg-gradient-to-br from-blue-50 to-indigo-100 flex items-center justify-center p-4">
        <div className="bg-white rounded-lg shadow-lg p-8 text-center">
          <div className="w-8 h-8 border-4 border-gray-300 border-t-blue-600 rounded-full animate-spin mx-auto mb-4" />
          <p className="text-gray-600">Loading your results...</p>
        </div>
      </div>
    );
  }

  if (state.kind === 'error') {
    return (
      <div className="min-h-screen bg-gradient-to-br from-blue-50 to-indigo-100 flex items-center justify-center p-4">
        <div className="bg-white rounded-lg shadow-lg p-8 max-w-md w-full" role="alert">
          <div className="flex gap-3 items-start mb-4">
            <AlertCircle className="w-6 h-6 text-red-600 flex-shrink-0 mt-1" />
            <div>
              <h2 className="font-bold text-red-900">Error Loading Results</h2>
              <p className="text-sm text-red-700 mt-1">{state.message}</p>
            </div>
          </div>
          <div className="flex gap-3">
            <button
              onClick={retry}
              className="flex-1 px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 transition-colors text-sm font-medium"
            >
              Retry
            </button>
            <button
              onClick={() => navigate('/')}
              className="flex-1 px-4 py-2 bg-gray-200 text-gray-900 rounded-lg hover:bg-gray-300 transition-colors text-sm font-medium"
            >
              Back to Upload
            </button>
          </div>
        </div>
      </div>
    );
  }

  const { result } = state;
  const tab = TABS.find((t) => t.id === activeTab) ?? TABS[0];

  return (
    <div className="min-h-screen bg-gray-50">
      <header className="bg-white border-b border-gray-200 sticky top-0 z-10">
        <div className="max-w-7xl mx-auto px-4 py-4 sm:px-6 lg:px-8 flex items-center justify-between gap-4">
          <button
            onClick={() => navigate('/')}
            className="text-xl sm:text-2xl font-bold text-gray-900 hover:text-blue-600 transition-colors text-left"
          >
            Lumen - Medical Report Analysis
          </button>
          <div className="flex gap-3">
            <button
              onClick={() => downloadJson(result)}
              className="flex items-center gap-2 px-4 py-2 text-sm font-medium text-gray-700 bg-white border border-gray-300 rounded-lg hover:bg-gray-50"
            >
              <Download className="w-4 h-4" /> Download
            </button>
            <button
              onClick={() => navigate('/')}
              className="flex items-center gap-2 px-4 py-2 text-sm font-medium text-white bg-blue-600 rounded-lg hover:bg-blue-700"
            >
              <Upload className="w-4 h-4" /> New Upload
            </button>
          </div>
        </div>
      </header>

      <div className="max-w-7xl mx-auto px-4 py-6 sm:px-6 lg:px-8">
        <nav className="bg-white rounded-lg shadow-sm border border-gray-200 mb-6" aria-label="Result sections">
          <div className="flex border-b border-gray-200 overflow-x-auto" role="tablist">
            {TABS.map(({ id, label, icon: Icon, badge }) => {
              const selected = id === tab.id;
              const count = badge(result);
              return (
                <button
                  key={id}
                  role="tab"
                  aria-selected={selected}
                  aria-label={`${label}-tab`}
                  onClick={() => setActiveTab(id)}
                  className={`flex items-center gap-2 px-6 py-3 text-sm font-medium border-b-2 transition-colors whitespace-nowrap ${
                    selected ? 'border-blue-600 text-blue-600' : 'border-transparent text-gray-600 hover:text-gray-900'
                  }`}
                >
                  <Icon className="w-4 h-4" />
                  {label}
                  {count > 0 && (
                    <span
                      className={`px-2 py-0.5 text-xs rounded-full ${
                        selected ? 'bg-blue-100 text-blue-700' : 'bg-gray-100 text-gray-700'
                      }`}
                    >
                      {count}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </nav>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <main className="lg:col-span-2 space-y-6" role="tabpanel">
            <ExtractionWarnings warnings={result.extraction_warnings} />
            {tab.render(result)}
          </main>

          <aside className="space-y-6">
            {result.urgency_level && <UrgencyCard level={result.urgency_level} />}

            {!!result.red_flags?.length && (
              <div className="bg-red-50 rounded-lg shadow-sm border-l-4 border-red-600 p-4">
                <h3 className="font-bold text-red-900 mb-3 flex items-center gap-2">
                  <AlertCircle className="w-5 h-5" /> Red Flags - Seek Immediate Care If:
                </h3>
                <ul className="space-y-2">
                  {result.red_flags.map((flag) => (
                    <li key={flag} className="flex items-start gap-2 text-red-800 text-sm">
                      <AlertTriangle className="w-4 h-4 flex-shrink-0 mt-0.5" />
                      <span>{flag}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <ProcessingDetails metadata={result.metadata} />

            {result.disclaimer && (
              <div className="bg-yellow-50 rounded-lg shadow-sm border-l-4 border-yellow-600 p-4">
                <div className="flex items-start gap-2">
                  <AlertTriangle className="w-4 h-4 text-yellow-600 flex-shrink-0 mt-0.5" />
                  <p className="text-xs text-yellow-800">
                    <strong>Important:</strong> {result.disclaimer}
                  </p>
                </div>
              </div>
            )}
          </aside>
        </div>
      </div>
    </div>
  );
};
