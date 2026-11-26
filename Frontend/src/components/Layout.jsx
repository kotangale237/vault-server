import { AppShell, Avatar, Badge, Box, Button, Divider, Group, NavLink, Text } from '@mantine/core';
import { ClipboardText, Eye, Key, ListChecks, ShieldCheck, SignOut, Table, UploadSimple, UsersThree } from '@phosphor-icons/react';
import { useQuery } from '@tanstack/react-query';
import { useDisclosure } from '@mantine/hooks';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';

import { ROLE_LABELS, logout, useAuth } from '../api/auth';
import client from '../api/client';
import logo from '../assets/iiitdmj_logo.png';
import ChangePasswordModal from './ChangePasswordModal';

const NAV_ITEMS = [
  { path: '/uploads', label: 'Uploads', icon: UploadSimple },
  { path: '/review-changes', label: 'Review Changes', icon: ListChecks, badge: true },
  { path: '/categorize-tables', label: 'Categorize Tables', icon: Table },
  { path: '/known-differences', label: 'Known Differences', icon: Eye },
  { path: '/integrity', label: 'Integrity', icon: ShieldCheck },
  { path: '/audit-log', label: 'Audit Log', icon: ClipboardText },
  { path: '/users', label: 'Users', icon: UsersThree, adminOnly: true },
];

function useDiffSummary() {
  return useQuery({
    queryKey: ['diff-summary'],
    queryFn: () => client.get('diff-records/summary/').then((res) => res.data),
    refetchInterval: 15000,
  });
}

const MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEPT', 'OCT', 'NOV', 'DEC'];

const today = () => {
  const now = new Date();
  return `${now.getDate()} ${MONTHS[now.getMonth()]} ${now.getFullYear()}`;
};

// Badges show exact counts up to 999 -- past that the number itself stops
// being useful at a glance, so it's abbreviated (e.g. "1.2k").
function formatBadgeCount(n) {
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}

function ReviewBadge() {
  const { data } = useDiffSummary();
  if (!data) return null;
  if (data.disputed > 0) {
    return <Badge color="red" size="sm">{formatBadgeCount(data.disputed)}</Badge>;
  }
  if (data.pending > 0) {
    return <Badge color="blue" variant="light" size="sm">{formatBadgeCount(data.pending)}</Badge>;
  }
  return null;
}

export default function Layout() {
  const location = useLocation();
  const navigate = useNavigate();
  const { username, fullName, role, isAdmin } = useAuth();
  const [passwordOpen, { open: openPassword, close: closePassword }] = useDisclosure(false);

  const handleLogout = () => {
    logout();
    navigate('/login');
  };

  return (
    <AppShell navbar={{ width: 240, breakpoint: 'sm' }} header={{ height: 66 }} padding="md">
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
          <Text size="xs" c="dimmed" fw={800} style={{ fontFamily: 'monospace' }}>
            {today()}
          </Text>
        </Group>
      </AppShell.Header>
      <AppShell.Navbar p="md" style={{ display: 'flex', flexDirection: 'column' }}>
        <Box style={{ flex: 1, overflowY: 'auto' }}>
          {NAV_ITEMS.filter((item) => !item.adminOnly || isAdmin).map((item) => {
            const isActive = location.pathname.startsWith(item.path);
            const Icon = item.icon;
            return (
              <NavLink
                key={item.path}
                label={item.label}
                leftSection={<Icon size={18} weight={isActive ? 'fill' : 'regular'} />}
                rightSection={item.badge ? <ReviewBadge /> : null}
                active={isActive}
                variant="filled"
                onClick={() => navigate(item.path)}
                mb={4}
                style={{ borderRadius: 6 }}
              />
            );
          })}
        </Box>
        <Divider mb="sm" />
        <Group justify="space-between" wrap="nowrap" gap="xs">
          <Group gap="xs" wrap="nowrap" style={{ minWidth: 0 }}>
            <Avatar color="blue" radius="xl" size="sm">
              {(username ?? '?').slice(0, 2).toUpperCase()}
            </Avatar>
            <Box style={{ minWidth: 0 }}>
              <Text size="sm" fw={600} truncate>{fullName}</Text>
              <Text size="xs" c="dimmed" truncate>{ROLE_LABELS[role] ?? 'No role'}</Text>
            </Box>
          </Group>
          <Button
            variant="subtle"
            size="xs"
            px={6}
            onClick={openPassword}
            aria-label="Change password"
            title="Change password"
          >
            <Key size={16} />
          </Button>
          <Button
            variant="subtle"
            color="red"
            size="xs"
            px={6}
            onClick={handleLogout}
            aria-label="Sign out"
            title="Sign out"
          >
            <SignOut size={16} />
          </Button>
        </Group>
      </AppShell.Navbar>
      <AppShell.Main style={{ height: 'calc(100vh - 66px)', overflow: 'auto' }}>
        <Outlet />
      </AppShell.Main>
      <ChangePasswordModal opened={passwordOpen} onClose={closePassword} />
    </AppShell>
  );
}
