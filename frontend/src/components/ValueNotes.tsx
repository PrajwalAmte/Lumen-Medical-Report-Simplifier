import React from 'react';
import { AlertTriangle, Info } from 'lucide-react';
import type { ValueProvenance } from '../types';

/** Small "please double-check" badge shown next to a test name. */
export const ReviewBadge: React.FC<{ value: ValueProvenance }> = ({ value }) =>
  value.review_note ? (
    <span
      className="inline-flex items-center gap-1 px-2 py-0.5 bg-amber-100 text-amber-800 text-xs font-medium rounded"
      title={value.review_note}
    >
      <AlertTriangle className="w-3 h-3" /> Check
    </span>
  ) : null;

/** Plain-language notes about how a value was read and compared. */
export const ValueNotes: React.FC<{ value: ValueProvenance }> = ({ value }) => {
  const notes: { text: string; tone: 'warn' | 'info' }[] = [];
  if (value.review_note) notes.push({ text: value.review_note, tone: 'warn' });
  if (value.range_source === 'catalog') {
    notes.push({
      text: "Typical range shown — we couldn't read your lab's own range for this test.",
      tone: 'info',
    });
  }
  if (value.conversion_note) notes.push({ text: value.conversion_note, tone: 'info' });
  if (value.source_page) notes.push({ text: `Found on page ${value.source_page} of your report.`, tone: 'info' });

  if (notes.length === 0) return null;

  return (
    <ul className="mt-2 space-y-1">
      {notes.map((n) => (
        <li
          key={n.text}
          className={`flex items-start gap-1.5 text-xs ${n.tone === 'warn' ? 'text-amber-800' : 'text-gray-500'}`}
        >
          {n.tone === 'warn' ? (
            <AlertTriangle className="w-3.5 h-3.5 flex-shrink-0 mt-px" />
          ) : (
            <Info className="w-3.5 h-3.5 flex-shrink-0 mt-px" />
          )}
          <span>{n.text}</span>
        </li>
      ))}
    </ul>
  );
};

/** Banner listing document-level issues the patient should know about. */
export const ExtractionWarnings: React.FC<{ warnings?: string[] }> = ({ warnings }) => {
  if (!warnings || warnings.length === 0) return null;
  return (
    <div className="bg-amber-50 border border-amber-200 rounded-lg p-4" role="status">
      <h3 className="font-semibold text-amber-900 text-sm mb-2 flex items-center gap-2">
        <AlertTriangle className="w-4 h-4" /> Please double-check against your report
      </h3>
      <ul className="space-y-1.5">
        {warnings.map((w) => (
          <li key={w} className="text-sm text-amber-800 flex items-start gap-2">
            <span className="text-amber-400 mt-0.5">•</span>
            <span>{w}</span>
          </li>
        ))}
      </ul>
    </div>
  );
};
