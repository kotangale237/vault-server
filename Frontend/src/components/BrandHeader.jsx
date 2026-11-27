import { Box, Group, Text } from '@mantine/core';

import logo from '../assets/iiitdmj_logo.png';

const MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEPT', 'OCT', 'NOV', 'DEC'];

const today = () => {
  const now = new Date();
  return `${now.getDate()} ${MONTHS[now.getMonth()]} ${now.getFullYear()}`;
};

// The institute's header bar: logo, name, "Vault Server", and today's date.
// One component, used by both the signed-in app and the login page, so they look like the same product.
export default function BrandHeader() {
  return (
    <Group h="100%" px="md" justify="space-between" wrap="nowrap">
      <Group gap="sm" wrap="nowrap">
        <Box component="img" src={logo} alt="PDPM IIITDM Jabalpur" h={40} />
        <Box style={{ borderLeft: '3px solid #15abff', paddingLeft: 12 }}>
          <Text fw={900} size="sm" lts={1} c="#0b1220">
            PDPM IIITDM <span style={{ color: '#15abff' }}>JABALPUR</span>
          </Text>
          <Text size="xs" c="dimmed" fw={800} style={{ fontFamily: 'monospace', letterSpacing: 2 }}>
            VAULT SERVER
          </Text>
        </Box>
      </Group>
      <Text size="xs" c="dimmed" fw={800} style={{ fontFamily: 'monospace' }}>
        {today()}
      </Text>
    </Group>
  );
}
