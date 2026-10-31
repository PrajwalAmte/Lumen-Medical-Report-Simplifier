import type { Metadata } from '../types';

const READ_FROM_LABELS: Record<string, string> = {
  digital_text: 'Digital PDF',
  tesseract: 'Scanned image (OCR)',
  paddle_table: 'Scanned table (OCR)',
  vlm: 'Image (AI vision)',
};

export const ProcessingDetails: React.FC<{ metadata: Metadata }> = ({ metadata }) => {
  const rows: [string, string][] = [
    ['Processing Time', `${metadata.processing_time_sec}s`],
    ['Read From', READ_FROM_LABELS[metadata.ocr_engine] || metadata.ocr_engine],
    ['LLM Provider', metadata.llm_provider],
    ['Model', metadata.model],
  ];
  return (
    <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-4">
      <h3 className="font-semibold text-gray-900 mb-3 text-sm">Processing Details</h3>
      <dl className="space-y-2 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="text-gray-600">{label}</dt>
            <dd className="font-medium text-gray-900 text-right">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
};
