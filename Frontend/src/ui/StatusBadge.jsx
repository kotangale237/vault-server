import { Badge } from '@mantine/core';
import { CheckCircle, CircleNotch, Minus, Warning, XCircle } from '@phosphor-icons/react';

import { TONE_COLORS } from './labels';

const TONE_ICONS = { good: CheckCircle, bad: XCircle, warn: Warning, busy: CircleNotch, neutral: Minus };

// A status as colour + icon + words, so it reads without relying on colour.
export default function StatusBadge({ tone = 'neutral', children, variant = 'light', ...rest }) {
  const Icon = TONE_ICONS[tone] ?? Minus;
  return (
    <Badge color={TONE_COLORS[tone] ?? 'gray'} variant={variant} leftSection={<Icon size={12} weight="bold" aria-hidden="true" />} {...rest}>
      {children}
    </Badge>
  );
}
