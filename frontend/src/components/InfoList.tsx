import type { LucideIcon } from 'lucide-react';

type Tone = 'plain' | 'yellow' | 'red' | 'orange' | 'blue' | 'green' | 'purple';

// Full class names (not interpolated) so Tailwind's JIT can see them.
const TONES: Record<Tone, { box: string; title: string; item: string; bullet: string }> = {
  plain: { box: '', title: 'text-gray-900', item: 'text-gray-700', bullet: 'text-gray-400' },
  yellow: { box: 'bg-yellow-50 rounded-lg p-4', title: 'text-yellow-900', item: 'text-yellow-800', bullet: 'text-yellow-400' },
  red: { box: 'bg-red-50 rounded-lg p-4', title: 'text-red-900', item: 'text-red-800', bullet: 'text-red-400' },
  orange: { box: 'bg-orange-50 rounded-lg p-4', title: 'text-orange-900', item: 'text-orange-800', bullet: 'text-orange-400' },
  blue: { box: 'bg-blue-50 rounded-lg p-4', title: 'text-blue-900', item: 'text-blue-800', bullet: 'text-blue-400' },
  green: { box: 'bg-green-50 rounded-lg p-4', title: 'text-green-900', item: 'text-green-800', bullet: 'text-green-400' },
  purple: { box: 'bg-purple-50 rounded-lg p-4', title: 'text-purple-900', item: 'text-purple-800', bullet: 'text-purple-400' },
};

interface Props {
  title: string;
  items?: string[] | null;
  tone?: Tone;
  icon?: LucideIcon;
}

/** A titled bullet list; renders nothing when there are no items. */
export const InfoList: React.FC<Props> = ({ title, items, tone = 'plain', icon: Icon }) => {
  if (!items?.length) return null;
  const style = TONES[tone];
  return (
    <div className={style.box}>
      <h4 className={`text-sm font-semibold mb-2 flex items-center gap-2 ${style.title}`}>
        {Icon && <Icon className="w-4 h-4" />} {title}
      </h4>
      <ul className="space-y-1">
        {items.map((item, i) => (
          <li key={`${i}-${item}`} className={`flex items-start gap-2 text-sm ${style.item}`}>
            <span className={`mt-1 ${style.bullet}`}>•</span>
            <span>{item}</span>
          </li>
        ))}
      </ul>
    </div>
  );
};
