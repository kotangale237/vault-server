import { AppShell, Avatar, Badge, Box, Button, Divider, Group, NavLink, Text } from '@mantine/core';
import { ClipboardText, Eye, House, Key, ListChecks, ShieldCheck, SignOut, Table, UploadSimple, UsersThree } from '@phosphor-icons/react';
import { useQuery } from '@tanstack/react-query';
import { useDisclosure } from '@mantine/hooks';
import { Suspense } from 'react';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';

import { ROLE_LABELS, logout, useAuth } from '../api/auth';
import client from '../api/client';
import TableSkeleton from '../ui/TableSkeleton';
import BrandHeader from './BrandHeader';
import ChangePasswordModal from './ChangePasswordModal';

const NAV_ITEMS = [
  { path: '/dashboard', label: 'Dashboard', icon: House },
  { path: '/uploads', label: 'Uploads', icon: UploadSimple },
  { path: '/review-changes', label: 'Review Changes', icon: ListChecks, badge: true },
  { path: '/categorize-tables', label: 'Categorize Tables', icon: Table },
  { path: '/known-differences', label: 'Known Differences', icon: Eye },
  { path: '/integrity', label: 'Integrity', icon: ShieldCheck, adminOnly: true },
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

// Badges show exact counts up to 999 -- past that the number itself stops
// being useful at a glance, so it's abbreviated (e.g. "1.2k").
function formatBadgeCount(n) {
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}

// `active` is true while the menu item itself is highlighted (solid blue): a pale-blue badge would
// vanish into that, so it switches to white with blue text.
function ReviewBadge({ active }) {
  const { data } = useDiffSummary();
  if (!data) return null;
  // Darker shades throughout: Mantine's default red and blue give 3.7-3.8:1 contrast for the numbers,
  // under the 4.5:1 needed to read small text comfortably.
  if (data.disputed > 0) {
    return (
      <Badge color="red.8" variant={active ? 'white' : 'filled'} c={active ? 'red.8' : undefined} size="sm">
        {formatBadgeCount(data.disputed)}
      </Badge>
    );
  }
  if (data.pending > 0) {
    return (
      <Badge color="blue" variant={active ? 'white' : 'light'} c="brand.7" size="sm">
        {formatBadgeCount(data.pending)}
      </Badge>
    );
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
    <>
    <a href="#main-content" className="skip-link">Skip to main content</a>
    <AppShell navbar={{ width: 240, breakpoint: 'sm' }} header={{ height: 66 }} padding="md">
      <AppShell.Header>
        <BrandHeader />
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
                rightSection={item.badge ? <ReviewBadge active={isActive} /> : null}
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
      <AppShell.Main id="main-content" tabIndex={-1} style={{ height: 'calc(100vh - 66px)', overflow: 'auto' }}>
        <Suspense fallback={<TableSkeleton />}>
          <Outlet />
        </Suspense>
      </AppShell.Main>
      <ChangePasswordModal opened={passwordOpen} onClose={closePassword} />
    </AppShell>
    </>
  );
}
