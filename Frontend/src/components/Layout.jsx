import { AppShell, Box, Button, Group, NavLink, Text } from '@mantine/core';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';

import { logout } from '../api/auth';
import logo from '../assets/iiitdmj_logo.png';

const NAV_ITEMS = [
  { path: '/tracked-tables', label: 'Tracked Tables' },
  { path: '/sync-batches', label: 'Sync Batches' },
  { path: '/diff-review', label: 'Diff Review' },
  { path: '/audit-log', label: 'Audit Log' },
];

const today = () =>
  new Date()
    .toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' })
    .toUpperCase();

export default function Layout() {
  const location = useLocation();
  const navigate = useNavigate();

  const handleLogout = () => {
    logout();
    navigate('/login');
  };

  return (
    <AppShell navbar={{ width: 220, breakpoint: 'sm' }} header={{ height: 66 }} padding="md">
      <AppShell.Header>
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
          <Group gap="sm" wrap="nowrap">
            <Text size="xs" c="dimmed" fw={800} style={{ fontFamily: 'monospace' }}>
              {today()}
            </Text>
            <Button variant="light" color="red" size="xs" onClick={handleLogout}>Sign out</Button>
          </Group>
        </Group>
      </AppShell.Header>
      <AppShell.Navbar p="md">
        {NAV_ITEMS.map((item) => (
          <NavLink
            key={item.path}
            label={item.label}
            active={location.pathname.startsWith(item.path)}
            onClick={() => navigate(item.path)}
          />
        ))}
      </AppShell.Navbar>
      <AppShell.Main>
        <Outlet />
      </AppShell.Main>
    </AppShell>
  );
}
