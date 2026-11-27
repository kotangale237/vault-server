import { ActionIcon, Badge, Button, Group, Modal, Pagination, Table, Tabs, Text, Textarea, Title } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { ArrowLeft } from '@phosphor-icons/react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { useAuth } from '../api/auth';
import client from '../api/client';
import { errorMessage } from '../api/errors';
import TableSkeleton from '../ui/TableSkeleton';
import usePageTitle from '../ui/usePageTitle';
import TierTabs from '../components/TierTabs';

const DECISION_LABELS = {
  accepted: { color: 'green', label: 'Accept' },
  rejected_breach: { color: 'red', label: 'Reject (breach)' },
  retained: { color: 'blue', label: 'Retain' },
  removed: { color: 'red', label: 'Remove' },
};

const CHANGE_TYPES = [
  { key: 'new', label: 'New' },
  { key: 'conflict', label: 'Conflicts' },
  { key: 'missing', label: 'Missing' },
];

function useTiers() {
  return useQuery({ queryKey: ['tiers'], queryFn: () => client.get('tiers/').then((res) => res.data) });
}

function useTableSummary(tierName) {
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

function resolutionActions(changeType) {
  if (changeType === 'conflict') {
    return [
      { status: 'accepted', label: 'Accept', color: 'green' },
      { status: 'rejected_breach', label: 'Reject (flag breach)', color: 'red' },
    ];
  }
  if (changeType === 'missing') {
    return [
      { status: 'retained', label: 'Retain on Vault', color: 'blue' },
      { status: 'removed', label: 'Remove from Vault', color: 'red' },
    ];
  }
  return [
    { status: 'accepted', label: 'Add', color: 'green' },
    { status: 'rejected_breach', label: 'Reject (flag breach)', color: 'red' },
  ];
}

const MAX_DISPLAY_LENGTH = 300;

function formatValue(val) {
  const text = String(val ?? '');
  if (text.length <= MAX_DISPLAY_LENGTH) return text;
  return `${text.slice(0, MAX_DISPLAY_LENGTH)}... (${text.length} chars total)`;
}

const cellStyle = { wordBreak: 'break-word', overflowWrap: 'anywhere' };

function FieldList({ value }) {
  if (!value) return <Text c="dimmed" size="sm">(none)</Text>;
  return (
    <Table withTableBorder verticalSpacing={4} style={{ tableLayout: 'fixed', width: '100%' }}>
      <Table.Tbody>
        {Object.entries(value).map(([field, val]) => (
          <Table.Tr key={field}>
            <Table.Td w={180}><Text size="sm" fw={600} style={cellStyle}>{field}</Text></Table.Td>
            <Table.Td><Text size="sm" style={cellStyle}>{formatValue(val)}</Text></Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  );
}

// undefined (field absent from this snapshot's columns) and null (field
// present but empty) both render as blank -- treat them as equal so a
// schema difference between baseline and upload doesn't get flagged as a
// "change" when nothing meaningful actually differs.
const normalize = (v) => (v ?? null);

function ConflictComparison({ oldValue, newValue }) {
  const fields = Array.from(new Set([...Object.keys(oldValue ?? {}), ...Object.keys(newValue ?? {})]));
  return (
    <Table withTableBorder verticalSpacing={4} style={{ tableLayout: 'fixed', width: '100%' }}>
      <Table.Thead>
        <Table.Tr>
          <Table.Th w={140}>Field</Table.Th>
          <Table.Th>Baseline (old)</Table.Th>
          <Table.Th>Upload (new)</Table.Th>
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {fields.map((field) => {
          const changed = normalize(oldValue?.[field]) !== normalize(newValue?.[field]);
          return (
            <Table.Tr key={field} bg={changed ? 'yellow.0' : undefined}>
              <Table.Td><Text size="sm" fw={600} style={cellStyle}>{field}</Text></Table.Td>
              <Table.Td><Text size="sm" style={cellStyle} c={changed ? 'red' : undefined}>{formatValue(oldValue?.[field])}</Text></Table.Td>
              <Table.Td><Text size="sm" style={cellStyle} c={changed ? 'green' : undefined} fw={changed ? 700 : 400}>{formatValue(newValue?.[field])}</Text></Table.Td>
            </Table.Tr>
          );
        })}
      </Table.Tbody>
    </Table>
  );
}

// A decision alone never applies anything -- it takes two different admins
// independently recording the same decision (see _cast_vote() on the
// backend). Votes are visible, not blind: whoever reviews second sees
// what the first admin picked before casting their own.
function VotesList({ decisions, currentUsername }) {
  if (!decisions || decisions.length === 0) {
    return <Text c="dimmed" size="sm">No review decisions yet.</Text>;
  }
  return (
    <Table withTableBorder verticalSpacing={4} style={{ tableLayout: 'fixed', width: '100%' }}>
      <Table.Tbody>
        {decisions.map((d) => {
          const meta = DECISION_LABELS[d.decision] ?? { color: 'gray', label: d.decision };
          const isYou = d.actor === currentUsername;
          return (
            <Table.Tr key={d.id}>
              <Table.Td w={140}><Text size="sm" fw={isYou ? 700 : 400}>{d.actor}{isYou ? ' (you)' : ''}</Text></Table.Td>
              <Table.Td w={160}><Badge color={meta.color} variant="light">{meta.label}</Badge></Table.Td>
              <Table.Td><Text size="xs" c="dimmed" style={cellStyle}>{d.note}</Text></Table.Td>
            </Table.Tr>
          );
        })}
      </Table.Tbody>
    </Table>
  );
}

function RowStatusBadge({ decisions, isDisputed }) {
  if (isDisputed) return <Badge color="red" variant="filled">Disputed</Badge>;
  if (!decisions || decisions.length === 0) return null;
  return <Badge color="blue" variant="light">1 of 2 decided ({decisions[0].actor})</Badge>;
}

function ReviewModal({ record, opened, onClose, onResolved, currentUsername }) {
  const { canVote } = useAuth();
  const [note, setNote] = useState('');
  const [liveRecord, setLiveRecord] = useState(record);
  const [outcome, setOutcome] = useState(null);
  const [pendingDecision, setPendingDecision] = useState(null);

  const resolve = useMutation({
    mutationFn: (status) => client.post(`diff-records/${record.id}/resolve/`, { status, note }),
    onSuccess: ({ data }) => {
      const { vote_outcome, ...updated } = data;
      setLiveRecord(updated);
      setOutcome(vote_outcome);
      setNote('');
      setPendingDecision(null);
      onResolved();
    },
    // An out-of-date change is withdrawn by the server, so the list must refresh to drop it.
    onError: () => onResolved(),
  });

  if (!record) return null;

  const shown = liveRecord ?? record;
  const myVote = (shown.decisions ?? []).find((d) => d.actor === currentUsername);
  const myDecision = myVote?.decision ?? null;

  return (
    <Modal opened={opened} onClose={onClose} title={shown.tracked_table_name} size="lg">
      <Group mb="md" gap="xs">
        <Badge color="gray">{shown.batch_filename}</Badge>
        <Badge>{shown.change_type}</Badge>
        {shown.is_disputed && <Badge color="red">Disputed</Badge>}
      </Group>

      {shown.change_type === 'conflict' ? (
        <ConflictComparison oldValue={shown.old_value} newValue={shown.new_value} />
      ) : (
        <FieldList value={shown.change_type === 'missing' ? shown.old_value : shown.new_value} />
      )}

      <Text fw={600} size="sm" mt="md" mb={4}>Approval required: {Math.max(0, (shown.decisions ?? []).length)} of 2 people have decided</Text>
      <VotesList decisions={shown.decisions} currentUsername={currentUsername} />

      {outcome === 'disputed' && (
        <Text c="red" size="sm" mt="sm">The two decisions disagree, so nothing has been applied. One person can change their decision to settle it.</Text>
      )}
      {outcome === 'awaiting_second' && (
        <Text c="blue" size="sm" mt="sm">Your decision is recorded. A second person must make the same decision before the change is applied.</Text>
      )}
      {outcome === 'applied' && (
        <Text c="green" size="sm" mt="sm">Two people made the same decision. The change has been applied to the baseline.</Text>
      )}

      {canVote && (
        <Textarea
          label="Note (optional)"
          mt="md"
          mb="md"
          value={note}
          onChange={(e) => setNote(e.currentTarget.value)}
        />
      )}
      {resolve.isError && <Text c="red" size="sm" mb="sm">{errorMessage(resolve.error, 'Could not save your decision.')}</Text>}
      {!canVote ? (
        <Text c="dimmed" size="sm" mt="md">Your role is read-only, so you can view this change but not decide on it.</Text>
      ) : shown.status === 'pending' ? (
        <Group>
          {resolutionActions(shown.change_type).map((action) => {
            const isCurrentDecision = myDecision === action.status;
            const isPendingChoice = pendingDecision === action.status;
            const isDisabled = isCurrentDecision || (pendingDecision !== null && !isPendingChoice);

            return (
              <Button
                key={action.status}
                color={action.color}
                loading={resolve.isPending && pendingDecision === action.status}
                disabled={isDisabled}
                onClick={() => {
                  if (isCurrentDecision) return;
                  if (isPendingChoice) {
                    resolve.mutate(action.status);
                    return;
                  }
                  setPendingDecision(action.status);
                }}
              >
                {isCurrentDecision ? `Selected: ${action.label}` : isPendingChoice ? `Confirm: ${action.label}` : action.label}
              </Button>
            );
          })}
        </Group>
      ) : (
        <Text c="dimmed" size="sm">Resolved -- no further action needed.</Text>
      )}
    </Modal>
  );
}

function ChangeSection({ tierName, trackedTableId, changeType, count, onChanged, currentUsername }) {
  const queryClient = useQueryClient();
  const { canVote } = useAuth();
  const [page, setPage] = useState(1);
  const [reviewing, setReviewing] = useState(null);
  const pageSize = 25;

  const { data, isLoading } = useQuery({
    queryKey: ['diff-records', tierName, trackedTableId, changeType, page],
    queryFn: () => client.get('diff-records/', {
      params: { tier: tierName, tracked_table: trackedTableId, change_type: changeType, status: 'pending', page, page_size: pageSize },
    }).then((res) => res.data),
    enabled: count > 0,
    refetchInterval: 5000,
  });

  const bulkApproveNew = useMutation({
    mutationFn: () => client.post('diff-records/bulk_approve_new/', {}, { params: { tier: tierName, tracked_table: trackedTableId } }),
    onSuccess: ({ data: result }) => {
      queryClient.invalidateQueries({ queryKey: ['diff-records', tierName, trackedTableId, changeType] });
      onChanged();
      const parts = [];
      if (result.applied) parts.push(`${result.applied} applied (two people agreed)`);
      if (result.awaiting_second) parts.push(`${result.awaiting_second} waiting for a second person's decision`);
      if (result.disputed) parts.push(`${result.disputed} disputed`);
      if (result.out_of_date) parts.push(`${result.out_of_date} out of date (the baseline changed since they were found; they were withdrawn)`);
      if (result.failed?.length) parts.push(`${result.failed.length} failed`);
      notifications.show({
        title: 'Approval recorded for new rows',
        message: parts.join(', ') || 'Nothing to approve.',
        color: result.failed?.length ? 'red' : 'blue',
      });
    },
  });

  const handleResolved = () => {
    queryClient.invalidateQueries({ queryKey: ['diff-records', tierName, trackedTableId, changeType] });
    onChanged();
  };

  if (count === 0) {
    return <Text c="dimmed" size="sm" mt="sm">Nothing pending.</Text>;
  }

  const rows = data?.results ?? [];
  const pageCount = data ? Math.max(1, Math.ceil(data.count / pageSize)) : 1;
  const hasPendingRowsForUser = rows.some((row) => !(row.decisions ?? []).some((d) => d.actor === currentUsername && d.decision === 'accepted'));
  // Missing rows only have old_value (they're gone from the upload); everything
  // else shows new_value -- the incoming data is what a reviewer needs to see.
  const rowValue = (row) => (row.change_type === 'missing' ? row.old_value : row.new_value);
  const columns = rows.length > 0 ? Object.keys(rowValue(rows[0]) ?? {}) : [];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      <Group justify="space-between" mb="xs" style={{ flexShrink: 0 }}>
        {rows[0]?.batch_filename ? (
          <Text c="dimmed" size="sm">Changes from: {rows[0].batch_filename}</Text>
        ) : <span />}
        {changeType === 'new' && canVote && (
          <Button
            size="xs"
            color="green"
            loading={bulkApproveNew.isPending}
            disabled={!hasPendingRowsForUser || bulkApproveNew.isPending}
            onClick={() => hasPendingRowsForUser && bulkApproveNew.mutate()}
          >
            Approve all new rows ({count})
          </Button>
        )}
      </Group>
      {isLoading ? (
        <TableSkeleton rows={5} />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
          <div style={{ flex: 1, minHeight: 0, overflow: 'auto', border: '1px solid var(--mantine-color-gray-3)' }}>
            <Table striped withTableBorder={false} highlightOnHover style={{ minWidth: columns.length * 140 }}>
              <Table.Thead style={{ position: 'sticky', top: 0, background: 'white', zIndex: 1 }}>
                <Table.Tr>
                  <Table.Th>Review status</Table.Th>
                  {columns.map((col) => <Table.Th key={col}>{col}</Table.Th>)}
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {rows.map((row) => (
                  <Table.Tr key={row.id} onClick={() => setReviewing(row)} style={{ cursor: 'pointer' }}>
                    <Table.Td><RowStatusBadge decisions={row.decisions} isDisputed={row.is_disputed} /></Table.Td>
                    {columns.map((col) => (
                      <Table.Td key={col}><Text size="xs" style={cellStyle}>{formatValue(rowValue(row)?.[col])}</Text></Table.Td>
                    ))}
                  </Table.Tr>
                ))}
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
        key={reviewing?.id}
        record={reviewing}
        opened={!!reviewing}
        onClose={() => setReviewing(null)}
        onResolved={handleResolved}
        currentUsername={currentUsername}
      />
    </div>
  );
}

function TableDetailView({ tierName, table, onBack, currentUsername }) {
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
        </Tabs>
      )}
    </div>
  );
}

function TableListView({ tierName, onSelectTable }) {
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
          <Table.Tr
            key={table.tracked_table}
            onClick={() => onSelectTable(table)}
            style={{ cursor: 'pointer' }}
          >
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

function parseDownloadFilename(contentDisposition) {
  if (!contentDisposition) return null;
  const utf8Match = contentDisposition.match(/filename\*=UTF-8''([^;]+)/i);
  if (utf8Match?.[1]) return decodeURIComponent(utf8Match[1]);
  const plainMatch = contentDisposition.match(/filename="?([^"]+)"?/i);
  return plainMatch?.[1] ?? null;
}

export default function ReviewChanges() {
  usePageTitle('Review Changes');
  const { data: tiers, isLoading: tiersLoading } = useTiers();
  const { data: globalSummary } = useTableSummary(null);
  const { username: currentUsername, isAdmin } = useAuth();
  const [isExportingBaseline, setIsExportingBaseline] = useState(false);
  const [activeTierId, setActiveTierId] = useState(null);
  const [selectedTable, setSelectedTable] = useState(null);

  const exportBaseline = async () => {
    setIsExportingBaseline(true);
    try {
      const response = await client.post('sync-batches/export_baseline/', {}, { responseType: 'blob' });
      const filename = parseDownloadFilename(response.headers['content-disposition']) ?? 'fusion_export.sql';
      const blobUrl = window.URL.createObjectURL(new Blob([response.data], { type: 'application/sql' }));
      const link = document.createElement('a');
      link.href = blobUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(blobUrl);
      notifications.show({ title: 'Baseline exported', message: `${filename} downloaded.`, color: 'green' });
    } catch (error) {
      const message = errorMessage(error, 'Could not export baseline.');
      notifications.show({ title: 'Export failed', message, color: 'red' });
    } finally {
      setIsExportingBaseline(false);
    }
  };

  if (tiersLoading) return <TableSkeleton />;

  const activeTier = (tiers ?? []).find((t) => t.id === activeTierId) ?? tiers?.[0];

  if (selectedTable) {
    return (
      <TableDetailView
        tierName={activeTier.name}
        table={selectedTable}
        onBack={() => setSelectedTable(null)}
        currentUsername={currentUsername}
      />
    );
  }

  return (
    <>
      <Group justify="space-between" mb="lg" align="flex-end">
        <Group gap="xs" align="baseline">
          <Title order={3}>Review Changes</Title>
          <Text c="dimmed" size="sm">
            {globalSummary ? `${globalSummary.length} tables have been modified across all tiers` : ' '}
          </Text>
        </Group>
        {isAdmin && (
          <Button variant="light" onClick={exportBaseline} loading={isExportingBaseline}>
            Export Baseline
          </Button>
        )}
      </Group>
      <TierTabs tiers={tiers} activeTierId={activeTier?.id} onChange={setActiveTierId} />
      {activeTier ? (
        <TableListView key={activeTier.id} tierName={activeTier.name} onSelectTable={setSelectedTable} />
      ) : (
        <Text c="dimmed">No tiers configured yet.</Text>
      )}
    </>
  );
}
