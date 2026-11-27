import { Box, Paper, Stack, Text } from '@mantine/core';

import BrandHeader from './BrandHeader';

// The frame shared by the signed-out screens (sign in, and choosing a first password): the
// institute's top bar, a line above the box, the box itself, and a small note below it.
export default function AuthShell({ lead, footer, children }) {
  return (
    <Box mih="100vh" bg="gray.0" style={{ display: 'flex', flexDirection: 'column' }}>
      <Box component="header" h={66} bg="white" style={{ borderBottom: '1px solid var(--mantine-color-gray-3)', flexShrink: 0 }}>
        <BrandHeader />
      </Box>

      {/* The empty space above and below is shared 3 : 7, so the box sits a little above the true
          centre (where the eye expects it) on any screen height, without ever crowding the top bar. */}
      <Stack component="main" align="center" justify="flex-start" gap="md" p="md" style={{ flex: 1 }}>
        <Box style={{ flex: 3 }} />
        {lead && <Text size="md" fw={500} c="gray.8" ta="center">{lead}</Text>}
        <Paper withBorder shadow="sm" p="xl" w="100%" maw={400}>{children}</Paper>
        {footer && <Text size="xs" c="dimmed" ta="center" maw={400}>{footer}</Text>}
        <Box style={{ flex: 7 }} />
      </Stack>
    </Box>
  );
}
