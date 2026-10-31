import { useState } from 'react';
import {
  ChevronDown,
  ChevronUp,
  Info,
  Search,
  Heart,
  Utensils,
  HelpCircle,
} from 'lucide-react';
import type { AbnormalValue } from '../types';
import { InfoList } from './InfoList';
import { ReviewBadge, ValueNotes } from './ValueNotes';

interface Props {
  values: AbnormalValue[];
}

const getSeverityClasses = (severity: string) => {
  const map: Record<string, { border: string; bg: string; text: string; value: string }> = {
    critical: {
      border: 'border-red-500',
      bg: 'bg-red-100 text-red-800',
      text: 'text-red-800',
      value: 'text-red-700',
    },
    severe: {
      border: 'border-red-500',
      bg: 'bg-red-100 text-red-800',
      text: 'text-red-800',
      value: 'text-red-700',
    },
    moderate: {
      border: 'border-orange-500',
      bg: 'bg-orange-100 text-orange-800',
      text: 'text-orange-800',
      value: 'text-orange-700',
    },
    mild: {
      border: 'border-yellow-500',
      bg: 'bg-yellow-100 text-yellow-800',
      text: 'text-yellow-800',
      value: 'text-yellow-700',
    },
  };
  return map[severity] || {
    border: 'border-gray-500',
    bg: 'bg-gray-100 text-gray-800',
    text: 'text-gray-800',
    value: 'text-gray-700',
  };
};

export const AbnormalValuesTab: React.FC<Props> = ({ values }) => {
  const [expandedName, setExpandedName] = useState<string | null>(null);

  if (!values || values.length === 0) {
    return (
      <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 text-gray-600">
        None of the values we found are outside their reference range.
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {values.map((value, idx) => {
        const isExpanded = expandedName === value.test_name;
        const sc = getSeverityClasses(value.severity);

        return (
          <div key={value.test_id || `${value.test_name}-${idx}`} className={`bg-white rounded-lg shadow-sm border-l-4 ${sc.border} overflow-hidden`}>
            <button
              onClick={() => setExpandedName(isExpanded ? null : value.test_name)}
              aria-expanded={isExpanded}
              className="w-full p-6 text-left hover:bg-gray-50 transition-colors"
            >
              <div className="flex items-center justify-between">
                <div className="flex-1">
                  <div className="flex flex-wrap items-center gap-2 mb-2">
                    <h3 className="text-lg font-bold text-gray-900">{value.test_name}</h3>
                    <span className={`px-2 py-1 ${sc.bg} text-xs font-medium rounded uppercase`}>
                      {value.direction ? `${value.direction} · ` : ''}{value.severity}
                    </span>
                    <ReviewBadge value={value} />
                  </div>
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
                    <div>
                      <span className="text-gray-600">Your Value: </span>
                      <span className={`font-bold ${sc.value}`}>{value.value}</span>
                    </div>
                    <div>
                      <span className="text-gray-600">
                        {value.range_source === 'catalog' ? 'Typical Range: ' : 'Normal Range: '}
                      </span>
                      <span className="font-medium text-gray-900">{value.normal_range}</span>
                    </div>
                  </div>
                  {!isExpanded && value.review_note && (
                    <p className="mt-2 text-xs text-amber-800">{value.review_note}</p>
                  )}
                </div>
                {isExpanded ? (
                  <ChevronUp className="w-5 h-5 text-gray-400 flex-shrink-0" />
                ) : (
                  <ChevronDown className="w-5 h-5 text-gray-400 flex-shrink-0" />
                )}
              </div>
            </button>

            {isExpanded && (
              <div className="px-6 pb-6 space-y-4 border-t border-gray-200 pt-4">
                <div>
                  <h4 className="text-sm font-semibold text-gray-900 mb-2 flex items-center gap-2">
                    <Info className="w-4 h-4" /> What This Means
                  </h4>
                  <p className="text-gray-700">{value.what_it_means}</p>
                  <ValueNotes value={value} />
                </div>

                <InfoList title="Common Causes" items={value.common_causes} icon={Search} />
                <div className="grid md:grid-cols-2 gap-4">
                  <InfoList title="Lifestyle Changes" items={value.lifestyle_recommendations} tone="blue" icon={Heart} />
                  <InfoList title="Dietary Changes" items={value.dietary_recommendations} tone="green" icon={Utensils} />
                </div>
                <InfoList title="Questions for Your Doctor" items={value.what_to_ask_doctor} tone="purple" icon={HelpCircle} />
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
};
