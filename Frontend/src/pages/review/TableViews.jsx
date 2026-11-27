import { ActionIcon, Badge, Group, Table, Tabs, Text, Title } from '@mantine/core';
import { ArrowLeft } from '@phosphor-icons/react';
import { useQuery } from '@tanstack/react-query';

import client from '../../api/client';
import { rowProps } from '../../ui/rowProps';
import TableSkeleton from '../../ui/TableSkeleton';
import ChangeSection from './ChangeSection';
import HistorySection from './HistorySection';
import { CHANGE_TYPES } from './shared';

export function useTableSummary(tierName) {
  return useQuery({
    queryKey: ['diff-table-summary', tierName],
    queryFn: () => client.get('diff-records/table_summary/', { params: tierName ? { tier: tierName } : {} }).then((res) => res.data),
    refetchInterval: 10000,
  });
}

function useCounts(tierName, trackedTableId) {
  return useQuery({
    queryKey: ['diff-counts', tierName, trackedTableId],
    queryFn: () => client.get('diff-records/counts/', {
      params: { tier: tierName, tracked_table: trackedTableId },
    }).then((res) => res.data),
    refetchInterval: 5000,
  });
}

export function TableDetailView({ tierName, table, onBack, currentUsername }) {
  const { data: counts, isLoading, refetch } = useCounts(tierName, table.tracked_table);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      <Group gap="xs" mb="md" style={{ flexShrink: 0 }}>
        <ActionIcon variant="subtle" onClick={onBack} aria-label="Back to tables">
          <ArrowLeft size={18} />
        </ActionIcon>
        <Title order={4}>{table.tracked_table_name}</Title>
      </Group>
      {isLoading ? (
        <TableSkeleton />
      ) : (
        <Tabs defaultValue="new" style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
          <Tabs.List style={{ flexShrink: 0 }}>
            {CHANGE_TYPES.map(({ key, label }) => (
              <Tabs.Tab key={key} value={key}>{label} ({counts?.[key] ?? 0})</Tabs.Tab>
            ))}
            <Tabs.Tab value="history" ml="auto">History</Tabs.Tab>
          </Tabs.List>
          {CHANGE_TYPES.map(({ key }) => (
            <Tabs.Panel key={key} value={key} pt="md" style={{ flex: 1, minHeight: 0 }}>
              <ChangeSection
                tierName={tierName}
                trackedTableId={table.tracked_table}
                changeType={key}
                count={counts?.[key] ?? 0}
                onChanged={refetch}
                currentUsername={currentUsername}
              />
            </Tabs.Panel>
          ))}
          <Tabs.Panel value="history" pt="md" style={{ flex: 1, minHeight: 0 }}>
            <HistorySection tierName={tierName} trackedTableId={table.tracked_table} currentUsername={currentUsername} />
          </Tabs.Panel>
        </Tabs>
      )}
    </div>
  );
}

export function TableListView({ tierName, onSelectTable }) {
  const { data, isLoading } = useTableSummary(tierName);

  if (isLoading) return <TableSkeleton />;
  if (!data || data.length === 0) return <Text c="dimmed">No pending changes in this tier.</Text>;

  return (
    <Table striped withTableBorder highlightOnHover>
      <Table.Thead>
        <Table.Tr>
          <Table.Th>Table</Table.Th>
          <Table.Th>New</Table.Th>
          <Table.Th>Conflicts</Table.Th>
          <Table.Th>Missing</Table.Th>
          <Table.Th>Total</Table.Th>
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {data.map((table) => (
          <Table.Tr key={table.tracked_table} {...rowProps(() => onSelectTable(table), `Open ${table.tracked_table_name}`)}>
            <Table.Td>{table.tracked_table_name}</Table.Td>
            <Table.Td>{table.new > 0 ? <Badge color="green" variant="light">{table.new}</Badge> : '-'}</Table.Td>
            <Table.Td>{table.conflict > 0 ? <Badge color="yellow" variant="light">{table.conflict}</Badge> : '-'}</Table.Td>
            <Table.Td>{table.missing > 0 ? <Badge color="red" variant="light">{table.missing}</Badge> : '-'}</Table.Td>
            <Table.Td><Text fw={600}>{table.total}</Text></Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  );
}
