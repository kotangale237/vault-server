import { Anchor, Text } from '@mantine/core';
import { useState } from 'react';

import { asText, cellStyle, formatValue, MAX_DISPLAY_LENGTH } from './shared';

// A value that may be very long. Cut short by default; "Show all" reveals the whole thing.
export default function ValueText({ value, expandable = false, ...textProps }) {
  const [open, setOpen] = useState(false);
  const full = asText(value);
  const isLong = full.length > MAX_DISPLAY_LENGTH;
  return (
    <>
      <Text size="sm" style={cellStyle} {...textProps}>
        {open || !isLong ? full : formatValue(value)}
      </Text>
      {expandable && isLong && (
        <Anchor component="button" type="button" size="xs" onClick={() => setOpen((o) => !o)}>
          {open ? 'Show less' : `Show all ${full.length.toLocaleString()} characters`}
        </Anchor>
      )}
    </>
  );
}
