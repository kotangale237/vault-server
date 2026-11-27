import { Badge, Button, Group, Modal, Pagination, Progress, Select, Table, Text, TextInput } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { MagnifyingGlass } from '@phosphor-icons/react';
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { useAuth } from '../../api/auth';
import client from '../../api/client';
import { errorMessage } from '../../api/errors';
import TableSkeleton from '../../ui/TableSkeleton';
import ReviewModal from './ReviewModal';
import {
  bulkSummary, cellStyle, changeSummary, formatValue, keyText, resolutionActions, REVIEW_FILTERS, SORTS,
} from './shared';
import useRecordNavigator from './useRecordNavigator';

const PAGE_SIZE = 25;

export function RowStatusBadge({ decisions, isDisputed }) {
  if (isDisputed) return <Badge color="red" variant="filled">Disputed</Badge>;
  if (!decisions || decisions.length === 0) return null;
  return <Badge color="blue" variant="light">1 of 2 decided ({decisions[0].actor})</Badge>;
}

// Opens a change from the keyboard as well as the mouse.
export const rowProps = (open, label) => ({
  tabIndex: 0,
  role: 'button',
  'aria-label': label,
  style: { cursor: 'pointer' },
  onClick: open,
  onKeyDown: (event) => {
    if (event.target !== event.currentTarget) return;
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      open();
    }
  },
});

// What the list shows depends on the kind of change: whole rows for new and missing ones, but for a
// conflict the interesting part is which columns changed, so that is shown instead.
function listLayout(rows, changeType) {
  if (changeType === 'conflict') return { kind: 'conflict', columns: [] };
  const value = (row) => (row.change_type === 'missing' ? row.old_value : row.new_value);
  return { kind: 'rows', columns: rows.length > 0 ? Object.keys(value(rows[0]) ?? {}) : [], value };
}

function BulkConfirm({ pending, bulk, matching, filtersActive, changeType, onConfirm, onClose }) {
  const running = !!bulk;
  const harsh = pending?.color === 'red';
  const kind = { new: 'new', conflict: 'conflicting', missing: 'missing' }[changeType];
  return (
    <Modal
      opened={!!pending}
      onClose={() => !running && onClose()}
      closeOnClickOutside={!running}
      closeOnEscape={!running}
      withCloseButton={!running}
      title={pending ? `${pending.label} for ${matching.toLocaleString()} ${kind} rows?` : ''}
    >
      <Text size="sm" mb="sm">
        This records <strong>your</strong> decision &quot;{pending?.label}&quot; on {filtersActive ? 'every row matching your search and filters' : `all ${matching.toLocaleString()} rows in this list`}
        {' '}(rows you have already decided this way are skipped). Nothing changes in the baseline until a
        second person makes the same decision on each row.
      </Text>
      {harsh && (
        <Text size="sm" c="red" mb="sm">
          This is a strong decision to make in bulk. If you are not sure about every row, narrow the list with
          the search and filters first, or decide the rows one by one.
        </Text>
      )}
      {running && (
        <>
          <Progress value={bulk.total ? Math.min(100, (bulk.done / bulk.total) * 100) : 100} animated mb={4} />
          <Text size="xs" c="dimmed" mb="sm" aria-live="polite">{bulk.done.toLocaleString()} of {bulk.total.toLocaleString()} done. Please keep this window open.</Text>
        </>
      )}
      <Group justify="flex-end">
        <Button variant="default" onClick={onClose} disabled={running}>Cancel</Button>
        <Button color={pending?.color} onClick={onConfirm} loading={running}>
          {pending ? `Yes, ${pending.label.toLowerCase()} all` : ''}
        </Button>
      </Group>
    </Modal>
  );
}

export default function ChangeSection({ tierName, trackedTableId, changeType, count, onChanged, currentUsername }) {
  const queryClient = useQueryClient();
  const { canVote } = useAuth();
  const [page, setPage] = useState(1);
  const [searchText, setSearchText] = useState('');
  const [search] = useDebouncedValue(searchText.trim(), 300);
  const [review, setReview] = useState('all');
  const [ordering, setOrdering] = useState('newest');
  const [confirming, setConfirming] = useState(null);
  const [bulk, setBulk] = useState(null);

  const filtersActive = !!search || review !== 'all';
  const filterParams = {
    tier: tierName,
    tracked_table: trackedTableId,
    ...(search ? { search } : {}),
    ...(review !== 'all' ? { review } : {}),
  };

  useEffect(() => { setPage(1); }, [search, review, ordering]);

  const { data, isLoading } = useQuery({
    queryKey: ['diff-records', tierName, trackedTableId, changeType, page, search, review, ordering],
    queryFn: () => client.get('diff-records/', {
      params: { ...filterParams, change_type: changeType, status: 'pending', ordering, page, page_size: PAGE_SIZE },
    }).then((res) => res.data),
    enabled: count > 0,
    refetchInterval: 5000,
    placeholderData: keepPreviousData,
  });

  const rows = data?.results ?? [];
  const matching = data?.count ?? 0;
  const { reviewing, open, close, nav } = useRecordNavigator(rows);

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['diff-records', tierName, trackedTableId, changeType] });
    queryClient.invalidateQueries({ queryKey: ['diff-history', tierName, trackedTableId] });
    onChanged();
  };

  // Works through the matching rows a chunk at a time, so no single request runs long.
  const runBulk = async () => {
    const action = confirming;
    const totals = { handled: 0, applied: 0, awaiting_second: 0, disputed: 0, out_of_date: 0, failed: [] };
    setBulk({ done: 0, total: matching });
    try {
      for (;;) {
        // eslint-disable-next-line no-await-in-loop
        const { data: result } = await client.post(
          'diff-records/bulk_decide/', { decision: action.status }, { params: { ...filterParams, change_type: changeType } },
        );
        ['handled', 'applied', 'awaiting_second', 'disputed', 'out_of_date'].forEach((k) => { totals[k] += result[k] ?? 0; });
        totals.failed.push(...(result.failed ?? []));
        setBulk({ done: totals.handled, total: Math.max(matching, totals.handled) });
        if (!result.remaining || !result.handled) break;
      }
      notifications.show({
        title: `"${action.label}" recorded for ${totals.handled.toLocaleString()} rows`,
        message: bulkSummary(totals),
        color: totals.failed.length ? 'red' : 'blue',
      });
    } catch (error) {
      notifications.show({
        title: `Stopped after ${totals.handled.toLocaleString()} rows`,
        message: `${errorMessage(error, 'Could not record the decision.')} ${bulkSummary(totals)}`,
        color: 'red',
      });
    } finally {
      setBulk(null);
      setConfirming(null);
      refresh();
    }
  };

  if (count === 0) {
    return <Text c="dimmed" size="sm" mt="sm">Nothing pending.</Text>;
  }

  const pageCount = Math.max(1, Math.ceil(matching / PAGE_SIZE));
  const layout = listLayout(rows, changeType);
  const bulkActions = canVote ? resolutionActions(changeType) : [];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      <Group mb="xs" gap="sm" align="flex-end" style={{ flexShrink: 0 }}>
        <TextInput
          label="Search"
          placeholder="Find a key or value"
          leftSection={<MagnifyingGlass size={16} />}
          value={searchText}
          onChange={(e) => setSearchText(e.currentTarget.value)}
          style={{ flex: 1, minWidth: 200 }}
        />
        <Select
          label="Show"
          data={REVIEW_FILTERS}
          value={review}
          onChange={(v) => setReview(v ?? 'all')}
          allowDeselect={false}
          w={220}
        />
        <Select
          label="Sort"
          data={SORTS}
          value={ordering}
          onChange={(v) => setOrdering(v ?? 'newest')}
          allowDeselect={false}
          w={150}
        />
      </Group>

      <Group justify="space-between" mb="xs" style={{ flexShrink: 0 }}>
        <Text c="dimmed" size="sm" aria-live="polite">
          {filtersActive ? `${matching.toLocaleString()} of ${count.toLocaleString()} match` : `${count.toLocaleString()} waiting`}
          {rows[0]?.batch_filename ? `. Changes from: ${rows[0].batch_filename}` : ''}
        </Text>
        {bulkActions.length > 0 && matching > 0 && (
          <Group gap="xs">
            <Text size="sm" c="dimmed">Same decision for all {matching.toLocaleString()}{filtersActive ? ' matching' : ''}:</Text>
            {bulkActions.map((action) => (
              <Button
                key={action.status}
                size="xs"
                variant="light"
                color={action.color}
                onClick={() => setConfirming(action)}
              >
                {action.label} all ({matching.toLocaleString()})
              </Button>
            ))}
          </Group>
        )}
      </Group>

      {isLoading ? (
        <TableSkeleton rows={5} />
      ) : rows.length === 0 ? (
        <Text c="dimmed" size="sm" mt="sm">No changes match your search and filters.</Text>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
          <div style={{ flex: 1, minHeight: 0, overflow: 'auto', border: '1px solid var(--mantine-color-gray-3)' }}>
            <Table
              striped
              withTableBorder={false}
              highlightOnHover
              style={{ minWidth: layout.kind === 'conflict' ? 600 : layout.columns.length * 140 }}
            >
              <Table.Thead style={{ position: 'sticky', top: 0, background: 'white', zIndex: 1 }}>
                <Table.Tr>
                  <Table.Th>Review status</Table.Th>
                  {layout.kind === 'conflict' ? (
                    <>
                      <Table.Th>Row</Table.Th>
                      <Table.Th>What changed (Vault → upload)</Table.Th>
                    </>
                  ) : layout.columns.map((col) => <Table.Th key={col}>{col}</Table.Th>)}
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {rows.map((row) => {
                  const summary = layout.kind === 'conflict' ? changeSummary(row) : null;
                  return (
                    <Table.Tr key={row.id} {...rowProps(() => open(row), `Review ${keyText(row)}`)}>
                      <Table.Td><RowStatusBadge decisions={row.decisions} isDisputed={row.is_disputed} /></Table.Td>
                      {layout.kind === 'conflict' ? (
                        <>
                          <Table.Td><Text size="xs" fw={600} style={cellStyle}>{keyText(row)}</Text></Table.Td>
                          <Table.Td>
                            {summary.lines.map((line) => <Text key={line} size="xs" style={cellStyle}>{line}</Text>)}
                            {summary.more > 0 && <Text size="xs" c="dimmed">and {summary.more} more</Text>}
                          </Table.Td>
                        </>
                      ) : layout.columns.map((col) => (
                        <Table.Td key={col}><Text size="xs" style={cellStyle}>{formatValue(layout.value(row)?.[col])}</Text></Table.Td>
                      ))}
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          </div>
          {pageCount > 1 && (
            <Group justify="center" mt="sm" style={{ flexShrink: 0 }}>
              <Pagination total={pageCount} value={page} onChange={setPage} />
            </Group>
          )}
        </div>
      )}

      <ReviewModal
        record={reviewing}
        opened={!!reviewing}
        onClose={close}
        onResolved={refresh}
        currentUsername={currentUsername}
        nav={nav}
      />
      <BulkConfirm
        pending={confirming}
        bulk={bulk}
        matching={matching}
        filtersActive={filtersActive}
        changeType={changeType}
        onConfirm={runBulk}
        onClose={() => setConfirming(null)}
      />
    </div>
  );
}
