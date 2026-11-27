import { ActionIcon, Alert, Button, Group, Pagination, Table, Text, TextInput, Title } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { ArrowLeft, CaretDown, CaretUp, MagnifyingGlass } from '@phosphor-icons/react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import client from '../../api/client';
import { errorMessage } from '../../api/errors';
import { rowProps } from '../../ui/rowProps';
import TableSkeleton from '../../ui/TableSkeleton';
import { cellStyle, formatValue } from '../review/shared';
import BaselineRowModal from './BaselineRowModal';

const PAGE_SIZE = 50;

function Cell({ value }) {
  if (value === null || value === undefined) return <Text size="xs" c="dimmed" fs="italic">null</Text>;
  return <Text size="xs" style={cellStyle}>{formatValue(value)}</Text>;
}

// Clicking a heading sorts by that column: first ascending, then descending, then back to the default order.
function nextOrdering(current, column) {
  if (current === column) return `-${column}`;
  if (current === `-${column}`) return '';
  return column;
}

export default function BaselineRows({ table, onBack }) {
  const [page, setPage] = useState(1);
  const [searchText, setSearchText] = useState('');
  const [search] = useDebouncedValue(searchText.trim(), 400);
  const [ordering, setOrdering] = useState('');
  const [open, setOpen] = useState(null);

  useEffect(() => { setPage(1); }, [search, ordering]);

  const { data, isLoading, error } = useQuery({
    queryKey: ['baseline-rows', table, page, search, ordering],
    queryFn: () => client.get('baseline/rows/', {
      params: { table, page, page_size: PAGE_SIZE, ...(search ? { search } : {}), ...(ordering ? { ordering } : {}) },
    }).then((res) => res.data),
    placeholderData: keepPreviousData,
    staleTime: 60000,
    refetchOnWindowFocus: false,
    retry: false,
  });

  const rows = data?.rows ?? [];
  const columns = data?.columns ?? [];
  const total = data?.total ?? null;
  const pageCount = total === null ? null : Math.max(1, Math.ceil(total / PAGE_SIZE));
  const keyColumns = new Set(data?.key_columns ?? []);
  const sortedBy = ordering.replace(/^-/, '');

  return (
    <>
      <Group gap="xs" mb="sm">
        <ActionIcon variant="subtle" onClick={onBack} aria-label="Back to the tables">
          <ArrowLeft size={18} />
        </ActionIcon>
        <Title order={4}>{table}</Title>
        <Text size="sm" c="dimmed" aria-live="polite">
          {data ? `${total === null ? 'Many' : total.toLocaleString()} ${search ? 'matching ' : ''}rows` : ''}
        </Text>
      </Group>

      <TextInput
        label="Search"
        placeholder="Find text in any column (files are not searched)"
        leftSection={<MagnifyingGlass size={16} />}
        value={searchText}
        onChange={(e) => setSearchText(e.currentTarget.value)}
        mb="sm"
        maw={460}
      />

      {error ? (
        <Alert color="red" title="Could not show this table">{errorMessage(error, 'Something went wrong.')}</Alert>
      ) : isLoading ? (
        <TableSkeleton rows={8} />
      ) : rows.length === 0 ? (
        <Text c="dimmed" size="sm">{search ? 'No rows match your search.' : 'This table has no rows.'}</Text>
      ) : (
        <>
          <div style={{ maxHeight: '62vh', overflow: 'auto', border: '1px solid var(--mantine-color-gray-3)' }}>
            <Table striped highlightOnHover withTableBorder={false} style={{ minWidth: columns.length * 140 }}>
              <Table.Thead style={{ position: 'sticky', top: 0, background: 'white', zIndex: 1 }}>
                <Table.Tr>
                  {columns.map((col) => (
                    <Table.Th
                      key={col.name}
                      aria-sort={sortedBy === col.name ? (ordering.startsWith('-') ? 'descending' : 'ascending') : 'none'}
                    >
                      <Button
                        variant="subtle"
                        color="dark"
                        size="compact-sm"
                        px={4}
                        onClick={() => setOrdering(nextOrdering(ordering, col.name))}
                        rightSection={sortedBy === col.name ? (ordering.startsWith('-') ? <CaretDown size={12} /> : <CaretUp size={12} />) : null}
                        title={`${col.type}${keyColumns.has(col.name) ? ' (identifies the row)' : ''}. Click to sort.`}
                      >
                        {col.name}{keyColumns.has(col.name) ? ' *' : ''}
                      </Button>
                    </Table.Th>
                  ))}
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {rows.map((row) => (
                  <Table.Tr key={row.ctid} {...rowProps(() => setOpen(row.ctid), `Open row ${row.ctid}`)}>
                    {columns.map((col) => <Table.Td key={col.name}><Cell value={row.values[col.name]} /></Table.Td>)}
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </div>
          <Group justify="center" mt="sm">
            {pageCount !== null ? (
              pageCount > 1 && <Pagination total={pageCount} value={page} onChange={setPage} />
            ) : (
              <>
                <Button variant="default" size="xs" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
                <Text size="sm">Page {page}</Text>
                <Button variant="default" size="xs" disabled={!data?.has_more} onClick={() => setPage(page + 1)}>Next</Button>
              </>
            )}
          </Group>
        </>
      )}

      <BaselineRowModal table={table} ctid={open} onClose={() => setOpen(null)} />
    </>
  );
}
