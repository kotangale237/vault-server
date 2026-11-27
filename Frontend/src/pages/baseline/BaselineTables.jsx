import { Alert, Badge, Table, Text, TextInput } from '@mantine/core';
import { MagnifyingGlass } from '@phosphor-icons/react';
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import client from '../../api/client';
import { errorMessage } from '../../api/errors';
import { formatDateTime } from '../../ui/format';
import { rowProps } from '../../ui/rowProps';
import TableSkeleton from '../../ui/TableSkeleton';

// Every table the baseline holds. Read-only; opening one is recorded in the Audit Log.
export default function BaselineTables({ onOpen }) {
  const [filter, setFilter] = useState('');
  const { data, isLoading, error } = useQuery({
    queryKey: ['baseline-tables'],
    queryFn: () => client.get('baseline/tables/').then((res) => res.data),
    staleTime: 60000,
    refetchOnWindowFocus: false,
  });

  if (isLoading) return <TableSkeleton />;
  if (error) return <Alert color="red">{errorMessage(error, 'Could not read the baseline.')}</Alert>;

  const needle = filter.trim().toLowerCase();
  const tables = (data ?? []).filter((t) => !needle || t.name.toLowerCase().includes(needle) || t.display_name.toLowerCase().includes(needle));
  const totalRows = (data ?? []).reduce((sum, t) => sum + (t.rows ?? 0), 0);

  return (
    <>
      <Text size="sm" c="dimmed" mb="sm">
        A read-only look at what the baseline holds: {(data ?? []).length.toLocaleString()} tables, {totalRows.toLocaleString()} rows.
        Nothing can be changed here. Opening a table or a row is recorded in the Audit Log.
      </Text>
      <TextInput
        label="Find a table"
        placeholder="Part of a table name"
        leftSection={<MagnifyingGlass size={16} />}
        value={filter}
        onChange={(e) => setFilter(e.currentTarget.value)}
        mb="sm"
        maw={360}
      />
      {tables.length === 0 ? (
        <Text c="dimmed" size="sm">{data?.length ? 'No table matches that name.' : 'The baseline is empty. Set the baseline on the Uploads page.'}</Text>
      ) : (
        <Table striped withTableBorder highlightOnHover>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Table</Table.Th>
              <Table.Th>Tier</Table.Th>
              <Table.Th ta="right">Rows</Table.Th>
              <Table.Th ta="right">Columns</Table.Th>
              <Table.Th>Last changed by a decision</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {tables.map((table) => (
              <Table.Tr key={table.name} {...rowProps(() => onOpen(table.name), `Open ${table.name}`)}>
                <Table.Td>
                  <Text size="sm" fw={600}>{table.display_name}</Text>
                  {table.display_name !== table.name && <Text size="xs" c="dimmed">{table.name}</Text>}
                </Table.Td>
                <Table.Td>{table.tier ? <Badge variant="light" color="gray">{table.tier}</Badge> : <Text size="sm" c="dimmed">Not tracked</Text>}</Table.Td>
                <Table.Td ta="right">{table.rows === null ? 'many' : table.rows.toLocaleString()}</Table.Td>
                <Table.Td ta="right">{table.columns}</Table.Td>
                <Table.Td><Text size="sm" c="dimmed">{table.last_change ? formatDateTime(table.last_change) : 'Never'}</Text></Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
    </>
  );
}
