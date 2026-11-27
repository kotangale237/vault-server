import { Alert, Badge, Button, Code, Group, Modal, Pagination, Table, Text, Title } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Eye } from '@phosphor-icons/react';
import { useState } from 'react';

import { useAuth } from '../api/auth';
import client from '../api/client';
import { errorMessage } from '../api/errors';
import EmptyState from '../ui/EmptyState';
import { daysSince, formatDate } from '../ui/format';
import TableSkeleton from '../ui/TableSkeleton';
import usePageTitle from '../ui/usePageTitle';

const CHANGE_LABELS = {
  missing: 'Missing from Fusion',
  conflict: 'Value differs',
  new: 'Extra row in Fusion',
};
const DECISION_LABELS = {
  retained: { color: 'blue', label: 'Kept in Vault' },
  rejected_breach: { color: 'red', label: 'Rejected (possible breach)' },
};
const PAGE_SIZE = 25;

// How long this difference has been around. Anything unfixed for months is worth chasing at the source.
function ageText(createdAt) {
  const days = Math.floor(daysSince(createdAt));
  if (days < 1) return 'today';
  if (days < 60) return `${days} day${days === 1 ? '' : 's'} ago`;
  const months = Math.floor(days / 30);
  return `${months} months ago`;
}

const keyText = (naturalKey) => Object.entries(naturalKey ?? {}).map(([k, v]) => `${k} = ${v}`).join(', ');

function DetailsModal({ record, onClose }) {
  if (!record) return null;
  return (
    <Modal opened onClose={onClose} title={`${record.tracked_table_name}: ${keyText(record.natural_key)}`} size="lg">
      {record.old_value && (
        <>
          <Text fw={600} size="sm" mb={4}>What the Vault holds</Text>
          <Code block mb="md">{JSON.stringify(record.old_value, null, 2)}</Code>
        </>
      )}
      {record.new_value && (
        <>
          <Text fw={600} size="sm" mb={4}>What the latest upload holds</Text>
          <Code block mb="md">{JSON.stringify(record.new_value, null, 2)}</Code>
        </>
      )}
      {!record.new_value && <Text size="sm" c="dimmed">The latest upload has no such row.</Text>}
    </Modal>
  );
}

export default function KnownDifferences() {
  usePageTitle('Known Differences');
  const queryClient = useQueryClient();
  const { canVote } = useAuth();
  const [page, setPage] = useState(1);
  const [viewing, setViewing] = useState(null);

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['known-differences', page],
    queryFn: () => client.get('diff-records/known/', { params: { page, page_size: PAGE_SIZE } }).then((res) => res.data),
  });

  const reopen = useMutation({
    mutationFn: (id) => client.post(`diff-records/${id}/reopen/`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['known-differences'] });
      queryClient.invalidateQueries({ queryKey: ['diff-records'] });
      queryClient.invalidateQueries({ queryKey: ['diff-summary'] });
      notifications.show({ title: 'Sent back for review', message: 'It now needs two fresh decisions.', color: 'blue' });
    },
    onError: (error) => notifications.show({
      title: 'Could not reopen', message: errorMessage(error), color: 'red',
    }),
  });

  const rows = data?.results ?? [];
  const pageCount = data ? Math.max(1, Math.ceil(data.count / PAGE_SIZE)) : 1;

  return (
    <>
      <Title order={3} mb="xs">Known Differences</Title>
      <Alert color="blue" mb="md">
        These were already decided in an earlier upload, and the latest upload still shows the identical difference,
        so they are not queued for review again. Nothing here changes the Vault. If the difference at Fusion changes,
        or the Vault&apos;s own row changes, it comes back as a new item. The underlying problem is still at Fusion,
        so these stay listed until it is fixed there.
      </Alert>
      {isError && <Text c="red">{errorMessage(error, 'Could not load known differences.')}</Text>}
      {isLoading ? (
        <TableSkeleton />
      ) : rows.length === 0 ? (
        <EmptyState icon={Eye} title="No known differences">
          Nothing already decided is still different at Fusion in the latest upload.
        </EmptyState>
      ) : (
        <Table striped withTableBorder>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Table</Table.Th>
              <Table.Th>Row</Table.Th>
              <Table.Th>What differs</Table.Th>
              <Table.Th>Decision</Table.Th>
              <Table.Th>Decided</Table.Th>
              <Table.Th>First seen</Table.Th>
              <Table.Th>Seen in</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.map((row) => {
              const decision = DECISION_LABELS[row.status] ?? { color: 'gray', label: row.status };
              return (
                <Table.Tr key={row.id}>
                  <Table.Td>{row.tracked_table_name}</Table.Td>
                  <Table.Td><Text size="sm" style={{ maxWidth: 260, wordBreak: 'break-word' }}>{keyText(row.natural_key)}</Text></Table.Td>
                  <Table.Td>{CHANGE_LABELS[row.change_type] ?? row.change_type}</Table.Td>
                  <Table.Td><Badge color={decision.color}>{decision.label}</Badge></Table.Td>
                  <Table.Td>
                    <Text size="sm">{row.resolved_by ?? ''}</Text>
                    <Text size="xs" c="dimmed">{formatDate(row.resolved_at)}</Text>
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{formatDate(row.created_at)}</Text>
                    <Text size="xs" c={daysSince(row.created_at) > 90 ? 'orange.8' : 'dimmed'}>{ageText(row.created_at)}</Text>
                  </Table.Td>
                  <Table.Td>{row.times_seen} upload{row.times_seen === 1 ? '' : 's'}</Table.Td>
                  <Table.Td>
                    <Group gap="xs" wrap="nowrap">
                      <Button size="xs" variant="subtle" onClick={() => setViewing(row)}>Details</Button>
                      {canVote && (
                        <Button
                          size="xs"
                          variant="light"
                          color="orange"
                          loading={reopen.isPending && reopen.variables === row.id}
                          onClick={() => reopen.mutate(row.id)}
                        >
                          Reopen
                        </Button>
                      )}
                    </Group>
                  </Table.Td>
                </Table.Tr>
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
      <DetailsModal record={viewing} onClose={() => setViewing(null)} />
    </>
  );
}
