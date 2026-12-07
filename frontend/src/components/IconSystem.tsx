import type { ReactNode } from 'react';

/** Standardized icon sizes (px) across UrbanLensAI */
export const ICON_SIZES = {
  xs: 12,
  sm: 14,
  md: 16,
  lg: 18,
  xl: 22,
  feature: 24,
  empty: 32,
} as const;

/** Unified stroke width for Lucide icons */
export const ICON_STROKE = 1.9;

/** Semantic color palette */
export const ICON_COLORS = {
  teal: '#2DD4BF',
  cyan: '#38BDF8',
  blue: '#60A5FA',
  green: '#10B981',
  purple: '#A78BFA',
  orange: '#F59E0B',
  red: '#EF4444',
  muted: '#94A3B8',
} as const;

export type IconTone = keyof typeof ICON_COLORS;

interface IconBadgeProps {
  children: ReactNode;
  tone?: IconTone;
  variant?: 'kpi' | 'feature' | 'heading';
  className?: string;
  title?: string;
}

const TONE_CLASS: Record<IconTone, string> = {
  teal: 'ul-tone-teal',
  cyan: 'ul-tone-cyan',
  blue: 'ul-tone-blue',
  green: 'ul-tone-green',
  purple: 'ul-tone-purple',
  orange: 'ul-tone-orange',
  red: 'ul-tone-red',
  muted: 'ul-tone-muted',
};

const VARIANT_CLASS: Record<'kpi' | 'feature' | 'heading', string> = {
  kpi: 'ul-icon-badge--kpi',
  feature: 'ul-icon-badge--feature',
  heading: 'ul-icon-badge--heading',
};

/** Subtle tinted icon container for KPI cards, feature cards, and section headings */
export function IconBadge({
  children,
  tone = 'cyan',
  variant = 'heading',
  className = '',
  title,
}: IconBadgeProps) {
  return (
    <span
      className={`ul-icon-badge ${VARIANT_CLASS[variant]} ${TONE_CLASS[tone]} ${className}`.trim()}
      title={title}
      aria-hidden={title ? undefined : true}
    >
      {children}
    </span>
  );
}
