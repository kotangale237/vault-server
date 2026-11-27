import {
  Anchor, Button, Card, Group, SimpleGrid, Skeleton, Stack, Text, ThemeIcon, Title,
} from '@mantine/core';
import {
  CheckCircle, ClipboardText, Eye, ListChecks, ShieldCheck, ShieldWarning, UploadSimple, UsersThree, Warning,
} from '@phosphor-icons/react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';

import { useAuth } from '../api/auth';
import client from '../api/client';
import { daysSince, formatDateTime, timeAgo } from '../ui/format';
import { BATCH_STATUS, INTEGRITY_STATUS, TONE_COLORS } from '../ui/labels';
import StatusBadge from '../ui/StatusBadge';
import usePageTitle from '../ui/usePageTitle';

const STALE_CHECK_DAYS = 7;
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

// What needs a person's attention right now, most serious first. Built only
// from the numbers the server sends, so the list is never out of step with them.
function attentionItems(data, { isAdmin, canVote }) {
  const items = [];
  const { review, uploads, integrity } = data;
  const check = integrity.latest;

  if (integrity.tampered) {
    items.push(isAdmin ? {
      key: 'tampered', tone: 'bad', icon: ShieldWarning, to: '/integrity', cta: 'See what changed',
      title: 'The baseline no longer matches what Vault wrote',
      detail: 'Something changed it outside the review process. Treat it as a possible breach until explained.',
    } : {
      key: 'tampered', tone: 'bad', icon: ShieldWarning,
      title: 'The baseline failed its latest integrity check',
      detail: 'Please ask an administrator before approving further changes.',
    });
  }
  if (uploads.latest?.status === 'failed') {
    items.push({
      key: 'failed', tone: 'bad', icon: UploadSimple, to: '/uploads', cta: 'Open uploads',
      title: `The last upload failed: ${uploads.latest.filename}`,
      detail: uploads.latest.error_message || 'It can be retried from the Uploads page.',
    });
  }
  if (review.disputed > 0) {
    items.push({
      key: 'disputed', tone: 'bad', icon: ListChecks, to: '/review-changes', cta: 'Open review',
      title: `${plural(review.disputed, 'change is', 'changes are')} disputed`,
      detail: 'Two people made different decisions, so it stays pending until the disagreement is settled.',
    });
  }
  if (uploads.held) {
    items.push({
      key: 'held', tone: 'warn', icon: UploadSimple, to: '/uploads', cta: isAdmin ? 'Review and decide' : 'View report',
      title: `An upload is waiting for confirmation: ${uploads.held.filename}`,
      detail: 'It looked unusual, so nothing from it reached review. New uploads are paused until it is confirmed or discarded.',
    });
  }
  if (isAdmin && check?.status === 'error') {
    items.push({
      key: 'check-error', tone: 'warn', icon: ShieldWarning, to: '/integrity', cta: 'Open integrity',
      title: 'The last integrity check could not run',
      detail: 'The baseline has not been verified since. Try running it again.',
    });
  }
  if (canVote && review.waiting_for_me > 0) {
    items.push({
      key: 'second', tone: 'warn', icon: ListChecks, to: '/review-changes', cta: 'Confirm changes',
      title: `${plural(review.waiting_for_me, 'change already has', 'changes already have')} a colleague's decision and ${review.waiting_for_me === 1 ? 'needs' : 'need'} yours`,
      detail: 'A change is only applied once two different people agree.',
    });
  }
  if (canVote && review.my_turn > 0) {
    items.push({
      key: 'vote', tone: 'busy', icon: ListChecks, to: '/review-changes', cta: 'Start reviewing',
      title: `${plural(review.my_turn, 'change needs', 'changes need')} your decision`,
      detail: 'Nobody has decided on these yet.',
    });
  }
  if (isAdmin && integrity.ledger_initialized && daysSince(check?.finished_at) > STALE_CHECK_DAYS) {
    items.push({
      key: 'stale-check', tone: 'warn', icon: ShieldCheck, to: '/integrity', cta: 'Run a check',
      title: check ? `No integrity check for ${Math.floor(daysSince(check.finished_at))} days` : 'The baseline has never been verified',
      detail: 'A regular check is how Vault notices changes made outside the review process.',
    });
  }
  if (isAdmin && !data.baseline_empty && !integrity.ledger_initialized) {
    items.push({
      key: 'no-ledger', tone: 'warn', icon: ShieldCheck, to: '/integrity', cta: 'Set up',
      title: 'Integrity tracking is not set up yet',
      detail: 'Set it up once you trust the current baseline, so later changes outside review can be detected.',
    });
  }
  if (isAdmin && data.baseline_empty) {
    items.push({
      key: 'empty', tone: 'busy', icon: UploadSimple, to: '/uploads', cta: 'Set baseline',
      title: 'There is no baseline yet',
      detail: 'Load your first dump as the trusted starting point.',
    });
  }
  if (isAdmin && data.voters < 2) {
    items.push({
      key: 'voters', tone: 'warn', icon: UsersThree, to: '/users', cta: 'Manage users',
      title: `Only ${plural(data.voters, 'active person', 'active people')} can make decisions`,
      detail: 'Every change needs two different people, so nothing can be approved until there are at least two.',
    });
  }
  return items;
}

function AttentionRow({ item }) {
  const Icon = item.icon;
  return (
    <Group wrap="nowrap" align="flex-start" justify="space-between">
      <Group wrap="nowrap" align="flex-start" gap="sm">
        <ThemeIcon color={TONE_COLORS[item.tone]} variant="light" size="lg" radius="md">
          <Icon size={20} aria-hidden="true" />
        </ThemeIcon>
        <div>
          <Text fw={600} size="sm">{item.title}</Text>
          <Text size="sm" c="dimmed">{item.detail}</Text>
        </div>
      </Group>
      {item.to && (
        <Button
          component={Link} to={item.to} size="xs" variant="light" color={TONE_COLORS[item.tone]}
          c={`${TONE_COLORS[item.tone]}.9`} style={{ flexShrink: 0 }}
        >
          {item.cta}
        </Button>
      )}
    </Group>
  );
}

function Stat({ label, value, hint, to, icon: Icon }) {
  return (
    <Card withBorder padding="md" component={to ? Link : 'div'} to={to} style={{ textDecoration: 'none', color: 'inherit' }}>
      <Group justify="space-between" mb={4}>
        <Text size="sm" c="dimmed" fw={600}>{label}</Text>
        {Icon && <Icon size={18} aria-hidden="true" color="var(--mantine-color-dimmed)" />}
      </Group>
      <Text fz={30} fw={700} lh={1.1}>{value}</Text>
      {hint && <Text size="xs" c="dimmed" mt={4}>{hint}</Text>}
    </Card>
  );
}

function uploadResult(latest) {
  const s = latest.diff_summary;
  if (latest.status !== 'diffed' || !s || Object.keys(s).length === 0) return '';
  const parts = [`${s.new_pending} to review`];
  if (s.known) parts.push(`${s.known} already decided`);
  return parts.join(', ');
}

export default function Dashboard() {
  usePageTitle('Dashboard');
  const { fullName, role, isAdmin, canVote } = useAuth();

  const { data, isLoading, isError } = useQuery({
    queryKey: ['dashboard'],
    queryFn: () => client.get('dashboard/').then((res) => res.data),
    refetchInterval: 15000,
  });
  const { data: activity } = useQuery({
    queryKey: ['audit-log', 'recent'],
    queryFn: () => client.get('audit-log/', { params: { page_size: 8 } }).then((res) => res.data.results),
    refetchInterval: 15000,
  });

  if (isLoading) {
    return (
      <Stack gap="md" role="status" aria-label="Loading">
        <Skeleton height={32} width={260} />
        <Skeleton height={140} />
        <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }}>{[0, 1, 2, 3].map((i) => <Skeleton key={i} height={90} />)}</SimpleGrid>
      </Stack>
    );
  }
  if (isError || !data) {
    return <Text c="red">Could not load the dashboard. Check that the Vault server is running.</Text>;
  }

  const items = attentionItems(data, { isAdmin, canVote });
  const { review, uploads, integrity } = data;
  const latest = uploads.latest;
  const check = integrity.latest;

  return (
    <Stack gap="lg">
      <div>
        <Title order={3}>Welcome, {fullName}</Title>
        <Text size="sm" c="dimmed">{role === 'auditor' ? 'You have read-only access.' : "Here's where things stand."}</Text>
      </div>

      <Card withBorder padding="md" aria-labelledby="attention-title">
        <Title order={5} id="attention-title" mb="sm">Needs your attention</Title>
        {items.length === 0 ? (
          <Group gap="sm">
            <ThemeIcon color="green" variant="light" size="lg" radius="md"><CheckCircle size={20} aria-hidden="true" /></ThemeIcon>
            <Text size="sm">Nothing needs your attention right now.</Text>
          </Group>
        ) : (
          <Stack gap="md">{items.map((item) => <AttentionRow key={item.key} item={item} />)}</Stack>
        )}
      </Card>

      <SimpleGrid cols={{ base: 1, sm: 2, lg: isAdmin ? 4 : 3 }}>
        <Stat
          label="Pending changes" value={review.pending} icon={ListChecks} to="/review-changes"
          hint={review.by_tier.length > 0 ? review.by_tier.map((t) => `${t.tier}: ${t.count}`).join(' · ') : 'All caught up'}
        />
        <Stat
          label="Known differences" value={data.known_differences} icon={Eye} to="/known-differences"
          hint="Already decided, still different at Fusion"
        />
        <Card withBorder padding="md">
          <Group justify="space-between" mb={4}>
            <Text size="sm" c="dimmed" fw={600}>Last upload</Text>
            <UploadSimple size={18} aria-hidden="true" color="var(--mantine-color-dimmed)" />
          </Group>
          {latest ? (
            <>
              <Text fw={600} size="sm" truncate>{latest.filename}</Text>
              <Group gap="xs" my={4}>
                <StatusBadge tone={(BATCH_STATUS[latest.status] ?? { tone: 'neutral' }).tone}>
                  {(BATCH_STATUS[latest.status] ?? { label: latest.status }).label}
                </StatusBadge>
              </Group>
              <Text size="xs" c="dimmed" title={formatDateTime(latest.uploaded_at)}>
                {timeAgo(latest.uploaded_at)} by {latest.uploaded_by}
              </Text>
              {uploadResult(latest) && <Text size="xs" c="dimmed">{uploadResult(latest)}</Text>}
            </>
          ) : (
            <Text size="sm" c="dimmed">No uploads yet.</Text>
          )}
        </Card>
        {isAdmin && (
          <Card withBorder padding="md" component={Link} to="/integrity" style={{ textDecoration: 'none', color: 'inherit' }}>
            <Group justify="space-between" mb={4}>
              <Text size="sm" c="dimmed" fw={600}>Baseline integrity</Text>
              <ShieldCheck size={18} aria-hidden="true" color="var(--mantine-color-dimmed)" />
            </Group>
            {!integrity.ledger_initialized ? (
              <>
                <StatusBadge tone="warn">Not set up</StatusBadge>
                <Text size="xs" c="dimmed" mt={6}>Vault is not yet watching for outside changes.</Text>
              </>
            ) : check ? (
              <>
                <StatusBadge tone={(INTEGRITY_STATUS[check.status] ?? { tone: 'neutral' }).tone}>
                  {(INTEGRITY_STATUS[check.status] ?? { label: check.status }).label}
                </StatusBadge>
                <Text size="xs" c="dimmed" mt={6} title={formatDateTime(check.finished_at ?? check.started_at)}>
                  Checked {timeAgo(check.finished_at ?? check.started_at)}
                </Text>
              </>
            ) : (
              <>
                <StatusBadge tone="warn">Never checked</StatusBadge>
                <Text size="xs" c="dimmed" mt={6}>Run a check to verify the baseline.</Text>
              </>
            )}
          </Card>
        )}
      </SimpleGrid>

      <Card withBorder padding="md" aria-labelledby="activity-title">
        <Group justify="space-between" mb="sm">
          <Title order={5} id="activity-title">Recent activity</Title>
          <Anchor component={Link} to="/audit-log" size="sm">View the full audit log</Anchor>
        </Group>
        {!activity ? (
          <Skeleton height={80} />
        ) : activity.length === 0 ? (
          <Text size="sm" c="dimmed">Nothing has happened yet.</Text>
        ) : (
          <Stack gap="xs" component="ul" m={0} p={0} style={{ listStyle: 'none' }}>
            {activity.map((entry) => (
              <li key={entry.id}>
                <Group gap="xs" wrap="nowrap" align="flex-start">
                  {entry.severity === 'alert'
                    ? <Warning size={16} color="var(--mantine-color-red-7)" aria-label="Important" style={{ marginTop: 3, flexShrink: 0 }} />
                    : <ClipboardText size={16} color="var(--mantine-color-dimmed)" aria-hidden="true" style={{ marginTop: 3, flexShrink: 0 }} />}
                  <Text size="sm">
                    <strong>{entry.actor_name}</strong> {entry.summary}
                    <Text span size="xs" c="dimmed" title={formatDateTime(entry.timestamp)}> · {timeAgo(entry.timestamp)}</Text>
                  </Text>
                </Group>
              </li>
            ))}
          </Stack>
        )}
      </Card>
    </Stack>
  );
}
