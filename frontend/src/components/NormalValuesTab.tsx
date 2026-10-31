import { CheckCircle } from 'lucide-react';
import type { NormalValue } from '../types';
import { ReviewBadge, ValueNotes } from './ValueNotes';

export const NormalValuesTab: React.FC<{ values: NormalValue[] }> = ({ values }) => {
  if (!values?.length) {
    return (
      <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 text-gray-600">
        No values within the normal range were found.
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {values.map((value, idx) => (
        <div
          key={value.test_id || `${value.test_name}-${idx}`}
          className="bg-white rounded-lg shadow-sm border-l-4 border-green-500 p-4"
        >
          <div className="flex items-start gap-3">
            <CheckCircle className="w-5 h-5 text-green-600 flex-shrink-0 mt-0.5" />
            <div className="flex-1">
              <div className="flex flex-wrap items-center gap-2 mb-1">
                <h3 className="font-bold text-gray-900">{value.test_name}</h3>
                <ReviewBadge value={value} />
              </div>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm mb-2">
                <div>
                  <span className="text-gray-600">Value: </span>
                  <span className="font-medium text-gray-900">{value.value}</span>
                </div>
                <div>
                  <span className="text-gray-600">
                    {value.range_source === 'catalog' ? 'Typical Range: ' : 'Normal Range: '}
                  </span>
                  <span className="font-medium text-gray-900">{value.normal_range}</span>
                </div>
              </div>
              {value.what_it_means && <p className="text-sm text-gray-700">{value.what_it_means}</p>}
              <ValueNotes value={value} />
            </div>
          </div>
        </div>
      ))}
    </div>
  );
};
