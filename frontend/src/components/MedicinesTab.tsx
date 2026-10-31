import { AlertCircle, AlertTriangle, Heart, Pill, Shield, Zap } from 'lucide-react';
import type { Medicine } from '../types';
import { InfoList } from './InfoList';

const TextSection: React.FC<{ title: string; text?: string | null; icon?: React.ReactNode; boxed?: boolean }> = ({
  title, text, icon, boxed,
}) =>
  text ? (
    <div className={boxed ? 'bg-green-50 rounded-lg p-4' : ''}>
      <h4 className={`text-sm font-semibold mb-1 flex items-center gap-2 ${boxed ? 'text-green-900' : 'text-gray-900'}`}>
        {icon} {title}
      </h4>
      <p className={`text-sm ${boxed ? 'text-green-800' : 'text-gray-700'}`}>{text}</p>
    </div>
  ) : null;

export const MedicinesTab: React.FC<{ medicines: Medicine[] }> = ({ medicines }) => {
  if (!medicines?.length) {
    return (
      <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-6 text-gray-600">
        No medicines detected
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {medicines.map((medicine, idx) => (
        <article key={`${medicine.name}-${idx}`} className="bg-white rounded-lg shadow-sm border border-gray-200 p-6">
          <div className="flex items-start gap-3 mb-4">
            <Pill className="w-6 h-6 text-blue-600 flex-shrink-0" />
            <div>
              <h3 className="text-lg font-bold text-gray-900">{medicine.name}</h3>
              {medicine.generic_name && <p className="text-sm text-gray-600">Generic: {medicine.generic_name}</p>}
            </div>
          </div>

          <div className="space-y-4">
            <TextSection title="Purpose" text={medicine.purpose} />
            <TextSection title="How It Works" text={medicine.mechanism} icon={<Zap className="w-4 h-4" />} />
            <TextSection title="How to Take" text={medicine.how_to_take} />

            <div className="grid md:grid-cols-2 gap-4">
              <InfoList title="Common Side Effects" items={medicine.common_side_effects} tone="yellow" />
              <InfoList title="Serious Side Effects" items={medicine.serious_side_effects} tone="red" icon={AlertCircle} />
            </div>
            <InfoList title="Drug Interactions" items={medicine.drug_interactions} tone="orange" icon={AlertTriangle} />
            <InfoList title="Precautions" items={medicine.precautions} icon={Shield} />
            <InfoList title="Lifestyle Tips" items={medicine.lifestyle_tips} tone="blue" icon={Heart} />

            <TextSection title="Generic Alternative" text={medicine.generic_alternative} boxed />
            <TextSection title="Cost Saving Tip" text={medicine.cost_saving_tip} boxed />
          </div>
        </article>
      ))}
    </div>
  );
};
