import {
  ActionIcon, Button, Code, Group, Pagination, Select, Switch, Table, Text, TextInput, Title, VisuallyHidden,
} from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { CaretDown, CaretRight, ClipboardText, Warning } from '@phosphor-icons/react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { Fragment, useState } from 'react';

import { errorMessage } from '../api/errors';
import client from '../api/client';
import EmptyState from '../ui/EmptyState';
import { formatDateTime, timeAgo } from '../ui/format';
import TableSkeleton from '../ui/TableSkeleton';
import usePageTitle from '../ui/usePageTitle';

const PAGE_SIZE = 50;
const CATEGORIES = [
  { value: 'uploads', label: 'Uploads' },
  { value: 'review', label: 'Review decisions' },
  { value: 'integrity', label: 'Integrity checks' },
  { value: 'users', label: 'Users and passwords' },
  { value: 'settings', label: 'Table and tier settings' },
];
const NO_FILTERS = { search: '', category: null, actor: null, dateFrom: '', dateTo: '', alertsOnly: false };

export default function AuditLog() {
  usePageTitle('Audit Log');
  const [filters, setFilters] = useState(NO_FILTERS);
  const [page, setPage] = useState(1);
  const [openId, setOpenId] = useState(null);
  const [search] = useDebouncedValue(filters.search, 300);

  // Changing any filter goes back to the first page.
  const change = (patch) => {
    setFilters((current) => ({ ...current, ...patch }));
    setPage(1);
  };

  const params = {
    page, page_size: PAGE_SIZE, q: search || undefined, category: filters.category || undefined,
    actor: filters.actor || undefined, date_from: filters.dateFrom || undefined, date_to: filters.dateTo || undefined,
    alerts: filters.alertsOnly ? 1 : undefined,
  };
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['audit-log', params],
    queryFn: () => client.get('audit-log/', { params }).then((res) => res.data),
    placeholderData: keepPreviousData,
  });
  const { data: actors } = useQuery({
    queryKey: ['audit-log-actors'],
    queryFn: () => client.get('audit-log/actors/').then((res) => res.data),
  });

  const filtered = JSON.stringify(filters) !== JSON.stringify(NO_FILTERS);
  const rows = data?.results ?? [];
  const pageCount = data ? Math.max(1, Math.ceil(data.count / PAGE_SIZE)) : 1;

  return (
    <>
      <Group justify="space-between" mb="xs" align="baseline">
        <Title order={3}>Audit Log</Title>
        {data && <Text size="sm" c="dimmed">{data.count} {data.count === 1 ? 'entry' : 'entries'}{filtered ? ' match' : ''}</Text>}
      </Group>
      <Text size="sm" c="dimmed" mb="md">
        A permanent record of who did what. Entries are never edited or removed here.
      </Text>

      <Group align="flex-end" gap="sm" mb="md" role="search" aria-label="Filter the audit log">
        <TextInput
          label="Search" placeholder="Person, file, table, note..." w={240}
          value={filters.search} onChange={(e) => change({ search: e.currentTarget.value })}
        />
        <Select
          label="Activity" placeholder="All activity" data={CATEGORIES} clearable w={200}
          value={filters.category} onChange={(value) => change({ category: value })}
        />
        <Select
          label="Person" placeholder="Anyone" data={actors ?? []} clearable searchable w={160}
          value={filters.actor} onChange={(value) => change({ actor: value })}
        />
        <TextInput
          type="date" label="From" value={filters.dateFrom}
          onChange={(e) => change({ dateFrom: e.currentTarget.value })}
        />
        <TextInput
          type="date" label="To" value={filters.dateTo}
          onChange={(e) => change({ dateTo: e.currentTarget.value })}
        />
        <Switch
          label="Important only" checked={filters.alertsOnly} mb={6}
          onChange={(e) => change({ alertsOnly: e.currentTarget.checked })}
        />
        {filtered && <Button variant="subtle" size="xs" mb={4} onClick={() => change(NO_FILTERS)}>Clear filters</Button>}
      </Group>

      {isError && <Text c="red" mb="sm">{errorMessage(error, 'Could not load the audit log.')}</Text>}
      {isLoading ? (
        <TableSkeleton rows={10} />
      ) : rows.length === 0 ? (
        <EmptyState icon={ClipboardText} title={filtered ? 'No entries match these filters' : 'Nothing has been recorded yet'}>
          {filtered ? 'Try removing a filter or widening the dates.' : 'Actions such as uploads and review decisions appear here as they happen.'}
        </EmptyState>
      ) : (
        <Table withTableBorder>
          <Table.Thead>
            <Table.Tr>
              <Table.Th w={190}>When</Table.Th>
              <Table.Th w={170}>Who</Table.Th>
              <Table.Th>What happened</Table.Th>
              <Table.Th w={44}><VisuallyHidden>Details</VisuallyHidden></Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.map((row) => {
              const open = openId === row.id;
              const alert = row.severity === 'alert';
              return (
                <Fragment key={row.id}>
                  <Table.Tr bg={alert ? 'red.0' : undefined}>
                    <Table.Td>
                      <Text size="sm">{formatDateTime(row.timestamp)}</Text>
                      <Text size="xs" c="dimmed">{timeAgo(row.timestamp)}</Text>
                    </Table.Td>
                    <Table.Td><Text size="sm" fw={600}>{row.actor_name}</Text></Table.Td>
                    <Table.Td>
                      <Group gap={6} wrap="nowrap" align="flex-start">
                        {alert && <Warning size={16} color="var(--mantine-color-red-7)" aria-label="Important" style={{ marginTop: 2, flexShrink: 0 }} />}
                        <Text size="sm" style={{ overflowWrap: 'anywhere' }}>{row.summary}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td>
                      <ActionIcon
                        variant="subtle" color="gray" size="sm" onClick={() => setOpenId(open ? null : row.id)}
                        aria-expanded={open} aria-label={open ? 'Hide technical details' : 'Show technical details'}
                      >
                        {open ? <CaretDown size={14} /> : <CaretRight size={14} />}
                      </ActionIcon>
                    </Table.Td>
                  </Table.Tr>
                  {open && (
                    <Table.Tr>
                      <Table.Td colSpan={4}>
                        <Text size="xs" c="dimmed" mb={4}>Action code: {row.action} · entry #{row.id}</Text>
                        <Code block>{JSON.stringify(row.details, null, 2)}</Code>
                      </Table.Td>
                    </Table.Tr>
                  )}
                </Fragment>
              );
            })}
          </Table.Tbody>
        </Table>
      )}
      {pageCount > 1 && (
        <Group justify="center" mt="md">
          <Pagination total={pageCount} value={page} onChange={setPage} />
        </Group>
      )}
    </>
  );
}
