import { AppShell, Group, NavLink, Text, Button } from '@mantine/core';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';

import { logout } from '../api/auth';

const NAV_ITEMS = [
  { path: '/tracked-tables', label: 'Tracked Tables' },
  { path: '/sync-batches', label: 'Sync Batches' },
  { path: '/diff-review', label: 'Diff Review' },
  { path: '/audit-log', label: 'Audit Log' },
];

export default function Layout() {
  const location = useLocation();
  const navigate = useNavigate();

  const handleLogout = () => {
    logout();
    navigate('/login');
  };

  return (
    <AppShell navbar={{ width: 220, breakpoint: 'sm' }} header={{ height: 56 }} padding="md">
      <AppShell.Header>
        <Group h="100%" px="md" justify="space-between">
          <Text fw={700}>Vault Server</Text>
          <Button variant="subtle" size="xs" onClick={handleLogout}>Sign out</Button>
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
