import { ArrowRight, BarChart3, Dumbbell, HelpCircle, Target, Utensils } from 'lucide-react';
import type { ResultResponse } from '../types';
import { InfoList } from './InfoList';

export const NextStepsTab: React.FC<{ result: ResultResponse }> = ({ result }) => {
  const plan = result.lifestyle_action_plan;
  return (
    <div className="space-y-6">
      {plan && (
        <section className="bg-white rounded-lg shadow-sm border border-gray-200 p-6">
          <h3 className="text-lg font-bold text-gray-900 mb-4 flex items-center gap-2">
            <Target className="w-5 h-5 text-blue-600" /> Lifestyle Action Plan
          </h3>
          <div className="grid md:grid-cols-2 gap-4">
            <InfoList title="Diet" items={plan.diet} tone="green" icon={Utensils} />
            <InfoList title="Exercise" items={plan.exercise} tone="blue" icon={Dumbbell} />
            <InfoList title="Habits" items={plan.habits} tone="purple" icon={Target} />
            <InfoList title="Monitoring" items={plan.monitoring} tone="orange" icon={BarChart3} />
          </div>
        </section>
      )}

      <section className="bg-white rounded-lg shadow-sm border border-gray-200 p-6">
        <h3 className="text-lg font-bold text-gray-900 mb-4 flex items-center gap-2">
          <ArrowRight className="w-5 h-5 text-blue-600" /> Next Steps
        </h3>
        {result.next_steps?.length ? (
          <ol className="space-y-3">
            {result.next_steps.map((step, idx) => (
              <li key={`${idx}-${step}`} className="flex gap-3">
                <span className="flex-shrink-0 w-6 h-6 rounded-full bg-blue-600 text-white flex items-center justify-center text-sm font-semibold">
                  {idx + 1}
                </span>
                <p className="text-gray-700 pt-0.5">{step}</p>
              </li>
            ))}
          </ol>
        ) : (
          <p className="text-gray-600">Follow your doctor's advice for any follow-up.</p>
        )}
      </section>

      {!!result.questions_to_ask_doctor?.length && (
        <section className="bg-white rounded-lg shadow-sm border border-gray-200 p-6">
          <h3 className="text-lg font-bold text-gray-900 mb-4 flex items-center gap-2">
            <HelpCircle className="w-5 h-5 text-purple-600" /> Questions to Ask Your Doctor
          </h3>
          <ul className="space-y-2">
            {result.questions_to_ask_doctor.map((question) => (
              <li key={question} className="flex gap-3 p-3 bg-purple-50 rounded-lg">
                <HelpCircle className="w-4 h-4 text-purple-600 flex-shrink-0 mt-0.5" />
                <p className="text-gray-700 text-sm">{question}</p>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
};
