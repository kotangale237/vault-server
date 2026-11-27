import { Badge, Group, Pagination, Table, Text, TextInput } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { MagnifyingGlass } from '@phosphor-icons/react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import client from '../../api/client';
import { formatDateTime } from '../../ui/format';
import { rowProps } from '../../ui/rowProps';
import TableSkeleton from '../../ui/TableSkeleton';
import ReviewModal from './ReviewModal';
import { cellStyle, DECISION_LABELS, keyText } from './shared';
import useRecordNavigator from './useRecordNavigator';

const PAGE_SIZE = 25;
const KIND = { new: 'New', conflict: 'Conflict', missing: 'Missing' };

// Changes that have already been decided and applied, most recent first. Read-only: opening one shows
// what was decided, by whom, and what the values were.
export default function HistorySection({ tierName, trackedTableId, currentUsername }) {
  const [page, setPage] = useState(1);
  const [searchText, setSearchText] = useState('');
  const [search] = useDebouncedValue(searchText.trim(), 300);

  useEffect(() => { setPage(1); }, [search]);

  const { data, isLoading } = useQuery({
    queryKey: ['diff-history', tierName, trackedTableId, page, search],
    queryFn: () => client.get('diff-records/', {
      params: {
        tier: tierName, tracked_table: trackedTableId, status: 'decided', ordering: 'recent_decision',
        page, page_size: PAGE_SIZE, ...(search ? { search } : {}),
      },
    }).then((res) => res.data),
    placeholderData: keepPreviousData,
  });

  const rows = data?.results ?? [];
  const total = data?.count ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const { reviewing, open, close, nav } = useRecordNavigator(rows);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      <Group mb="xs" align="flex-end" style={{ flexShrink: 0 }}>
        <TextInput
          label="Search"
          placeholder="Find a key or value"
          leftSection={<MagnifyingGlass size={16} />}
          value={searchText}
          onChange={(e) => setSearchText(e.currentTarget.value)}
          style={{ flex: 1, minWidth: 200 }}
        />
        <Text c="dimmed" size="sm" pb={6} aria-live="polite">{total.toLocaleString()} decided</Text>
      </Group>

      {isLoading ? (
        <TableSkeleton rows={5} />
      ) : rows.length === 0 ? (
        <Text c="dimmed" size="sm" mt="sm">
          {search ? 'No decided changes match your search.' : 'Nothing has been decided for this table yet.'}
        </Text>
      ) : (
        <div style={{ flex: 1, minHeight: 0, overflow: 'auto', border: '1px solid var(--mantine-color-gray-3)' }}>
          <Table striped withTableBorder={false} highlightOnHover>
            <Table.Thead style={{ position: 'sticky', top: 0, background: 'white', zIndex: 1 }}>
              <Table.Tr>
                <Table.Th>Decided</Table.Th>
                <Table.Th>Row</Table.Th>
                <Table.Th>Kind</Table.Th>
                <Table.Th>Outcome</Table.Th>
                <Table.Th>Decided by</Table.Th>
                <Table.Th>Note</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map((row) => {
                const outcome = DECISION_LABELS[row.status] ?? { color: 'gray', label: row.status };
                return (
                  <Table.Tr key={row.id} {...rowProps(() => open(row), `Show ${keyText(row)}`)}>
                    <Table.Td><Text size="xs">{formatDateTime(row.resolved_at)}</Text></Table.Td>
                    <Table.Td><Text size="xs" fw={600} style={cellStyle}>{keyText(row)}</Text></Table.Td>
                    <Table.Td><Text size="xs">{KIND[row.change_type] ?? row.change_type}</Text></Table.Td>
                    <Table.Td><Badge color={outcome.color} variant="light">{outcome.label}</Badge></Table.Td>
                    <Table.Td><Text size="xs">{(row.decisions ?? []).map((d) => d.actor).join(' and ')}</Text></Table.Td>
                    <Table.Td><Text size="xs" c="dimmed" style={cellStyle}>{row.resolution_note}</Text></Table.Td>
                  </Table.Tr>
                );
              })}
            </Table.Tbody>
          </Table>
        </div>
      )}
      {pageCount > 1 && (
        <Group justify="center" mt="sm" style={{ flexShrink: 0 }}>
          <Pagination total={pageCount} value={page} onChange={setPage} />
        </Group>
      )}

      <ReviewModal
        record={reviewing}
        opened={!!reviewing}
        onClose={close}
        onResolved={() => {}}
        currentUsername={currentUsername}
        nav={nav}
      />
    </div>
  );
}
