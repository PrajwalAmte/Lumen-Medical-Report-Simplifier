import { AlertCircle, AlertTriangle, CheckCircle, Clock, type LucideIcon } from 'lucide-react';
import type { ResultResponse } from '../types';

type Urgency = NonNullable<ResultResponse['urgency_level']>;

const URGENCY: Record<Urgency, { icon: LucideIcon; text: string; card: string; iconColor: string; titleColor: string; bodyColor: string }> = {
  emergency: {
    icon: AlertCircle, text: 'Seek immediate medical attention',
    card: 'bg-red-50 border-red-600', iconColor: 'text-red-600', titleColor: 'text-red-900', bodyColor: 'text-red-800',
  },
  urgent: {
    icon: AlertTriangle, text: 'Schedule an urgent appointment with your doctor',
    card: 'bg-orange-50 border-orange-600', iconColor: 'text-orange-600', titleColor: 'text-orange-900', bodyColor: 'text-orange-800',
  },
  soon: {
    icon: Clock, text: 'Schedule an appointment within 1–2 weeks',
    card: 'bg-yellow-50 border-yellow-600', iconColor: 'text-yellow-600', titleColor: 'text-yellow-900', bodyColor: 'text-yellow-800',
  },
  routine: {
    icon: CheckCircle, text: 'Routine follow-up as advised',
    card: 'bg-green-50 border-green-600', iconColor: 'text-green-600', titleColor: 'text-green-900', bodyColor: 'text-green-800',
  },
};

export const UrgencyCard: React.FC<{ level: Urgency }> = ({ level }) => {
  const style = URGENCY[level] ?? URGENCY.routine;
  const Icon = style.icon;
  return (
    <div className={`rounded-lg shadow-sm border-l-4 p-4 ${style.card}`}>
      <div className="flex items-start gap-3">
        <Icon className={`w-5 h-5 flex-shrink-0 mt-0.5 ${style.iconColor}`} />
        <div>
          <h3 className={`font-bold text-sm mb-1 ${style.titleColor}`}>
            Urgency: <span className="capitalize">{level}</span>
          </h3>
          <p className={`text-sm ${style.bodyColor}`}>{style.text}</p>
        </div>
      </div>
    </div>
  );
};
