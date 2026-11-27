import {
  Alert, Badge, Button, FileButton, Group, List, Modal, Stack, Table, Text, TextInput, Textarea, Title,
} from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { UploadSimple } from '@phosphor-icons/react';

import { useAuth } from '../api/auth';
import client from '../api/client';
import { errorMessage } from '../api/errors';
import EmptyState from '../ui/EmptyState';
import { formatDate, formatDateTime } from '../ui/format';
import { BATCH_STATUS } from '../ui/labels';
import StatusBadge from '../ui/StatusBadge';
import TableSkeleton from '../ui/TableSkeleton';
import usePageTitle from '../ui/usePageTitle';

const ACTIVE_STATUSES = ['pending', 'staging', 'diffing'];
const TYPE_LABELS = { diff: 'Compare', seed_baseline: 'Set Baseline' };
const todayLocal = () => new Date().toLocaleDateString('en-CA'); // YYYY-MM-DD in local time

// PostgreSQL archives (*.dump and friends) record when they were made, so the server reads the date from
// inside the file. Plain .sql files don't, so for those the date has to be typed.
const looksLikeArchive = (file) => /\.(dump|backup|tar)$/i.test(file.name);
const ACCEPTED_FILES = '.dump,.backup,.tar,.sql';

const errorText = (error) => errorMessage(error, 'That failed. Check the file and try again.');

// What the upload did, in words: new items to review versus ones already
// decided / still waiting from an earlier upload.
function summaryText(row) {
  const s = row.diff_summary;
  if (row.batch_type !== 'diff' || row.status !== 'diffed' || !s || Object.keys(s).length === 0) return '';
  const parts = [`${s.new_pending} to review`];
  if (s.known) parts.push(`${s.known} already decided`);
  if (s.carried_over) parts.push(`${s.carried_over} still waiting from before`);
  if (s.superseded) parts.push(`${s.superseded} replaced`);
  return parts.join(', ');
}

function ReportModal({ batch, opened, onClose, canDecide, onChanged }) {
  const [note, setNote] = useState('');
  const report = batch?.preflight ?? {};
  const warnings = report.warnings ?? [];
  const info = report.info ?? [];
  const waiting = batch?.status === 'needs_confirmation';

  const decide = useMutation({
    mutationFn: ({ action }) => client.post(`sync-batches/${batch.id}/${action}/`, { note }),
    onSuccess: (_, { action }) => {
      notifications.show({
        title: action === 'confirm' ? 'Upload confirmed' : 'Upload discarded',
        message: action === 'confirm' ? 'It is being loaded into review now.' : 'Nothing from it reached review.',
        color: action === 'confirm' ? 'blue' : 'gray',
      });
      setNote('');
      onChanged();
      onClose();
    },
  });

  if (!batch) return null;
  return (
    <Modal opened={opened} onClose={onClose} title={`Report: ${batch.source_filename}`} size="lg">
      {waiting && (
        <Alert color="orange" mb="md" title="This upload was held">
          Nothing from it has reached review yet. Read the warnings below, then confirm it or discard it.
        </Alert>
      )}
      {report.source?.database && (
        <Text size="sm" mb="xs">
          Made {report.source.created_at ? `on ${formatDateTime(report.source.created_at.replace(' ', 'T'))} ` : ''}
          from the database <strong>{report.source.database}</strong>
          {report.source.server_version ? ` (PostgreSQL ${report.source.server_version.split(' ')[0]})` : ''}
          {report.source.tables_in_archive !== undefined ? `, ${report.source.tables_in_archive} tables.` : '.'}
        </Text>
      )}
      {report.tracked_total !== undefined && (
        <Text size="sm" mb="sm">
          Found <strong>{report.tracked_found}</strong> of <strong>{report.tracked_total}</strong> tracked tables in this file.
        </Text>
      )}
      {warnings.length === 0 && <Text size="sm" c="dimmed" mb="sm">No warnings.</Text>}
      <Stack gap="xs" mb="md">
        {warnings.map((w, index) => (
          <Alert key={`${w.code}-${index}`} color="orange" variant="light" title={w.message}>
            {w.items?.length > 0 && (
              <List size="xs" spacing={2}>
                {w.items.map((item) => <List.Item key={item}>{item}</List.Item>)}
              </List>
            )}
          </Alert>
        ))}
        {info.map((w) => (
          <Alert key={w.code} color="gray" variant="light" title={w.message}>
            {w.items?.length > 0 && (
              <List size="xs" spacing={2}>
                {w.items.map((item) => <List.Item key={item}>{item}</List.Item>)}
              </List>
            )}
          </Alert>
        ))}
      </Stack>
      {(report.top_tables ?? []).length > 0 && (
        <>
          <Text fw={600} size="sm" mb={4}>Biggest new changes</Text>
          <Table withTableBorder mb="md">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Table</Table.Th>
                <Table.Th>Vault rows</Table.Th>
                <Table.Th>File rows</Table.Th>
                <Table.Th>New</Table.Th>
                <Table.Th>Changed</Table.Th>
                <Table.Th>Missing</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {report.top_tables.map((t) => (
                <Table.Tr key={t.table}>
                  <Table.Td>{t.table}</Table.Td>
                  <Table.Td>{t.baseline_rows}</Table.Td>
                  <Table.Td>{t.dump_rows}</Table.Td>
                  <Table.Td>{t.new}</Table.Td>
                  <Table.Td>{t.conflict}</Table.Td>
                  <Table.Td>{t.missing}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </>
      )}
      {waiting && canDecide && (
        <>
          <Textarea
            label="Reason (required to confirm)"
            description="This is written to the audit log."
            value={note}
            onChange={(e) => setNote(e.currentTarget.value)}
            mb="sm"
          />
          {decide.isError && <Text c="red" size="sm" mb="sm">{errorText(decide.error)}</Text>}
          <Group>
            <Button
              loading={decide.isPending && decide.variables?.action === 'confirm'}
              disabled={note.trim().length < 3 || decide.isPending}
              onClick={() => decide.mutate({ action: 'confirm' })}
            >
              Confirm and send to review
            </Button>
            <Button
              variant="light"
              color="red"
              loading={decide.isPending && decide.variables?.action === 'discard'}
              disabled={decide.isPending}
              onClick={() => decide.mutate({ action: 'discard' })}
            >
              Discard this upload
            </Button>
          </Group>
        </>
      )}
    </Modal>
  );
}

function WithdrawModal({ batch, opened, onClose, onChanged }) {
  const [note, setNote] = useState('');
  const withdraw = useMutation({
    mutationFn: () => client.post(`sync-batches/${batch.id}/withdraw/`, { note }),
    onSuccess: ({ data }) => {
      const d = data.withdrawn;
      notifications.show({
        title: 'Upload withdrawn',
        message: `${d.removed_from_review} item(s) removed from review, ${d.earlier_items_restored} earlier item(s) restored`
          + (d.already_applied_and_kept ? `, ${d.already_applied_and_kept} already-applied change(s) kept.` : '.'),
        color: 'blue',
      });
      setNote('');
      onChanged();
      onClose();
    },
  });
  if (!batch) return null;
  return (
    <Modal opened={opened} onClose={onClose} title={`Withdraw ${batch.source_filename}?`}>
      <Text size="sm" mb="sm">
        Use this if the wrong file was uploaded. All of this upload&apos;s items that are still waiting are removed from
        review, decisions on it that did not change the baseline are forgotten, and any earlier items it had replaced
        come back with their votes.
      </Text>
      <Alert color="yellow" mb="md">
        Changes from this upload that two people already approved are <strong>already in the baseline</strong> and are not
        undone. Only the most recent upload can be withdrawn.
      </Alert>
      <Textarea label="Reason (optional)" value={note} onChange={(e) => setNote(e.currentTarget.value)} mb="sm" />
      {withdraw.isError && <Text c="red" size="sm" mb="sm">{errorText(withdraw.error)}</Text>}
      <Button color="red" fullWidth loading={withdraw.isPending} onClick={() => withdraw.mutate()}>
        Withdraw this upload
      </Button>
    </Modal>
  );
}

export default function Uploads() {
  usePageTitle('Uploads');
  const queryClient = useQueryClient();
  const { isAdmin } = useAuth();
  const [dumpDate, setDumpDate] = useState(todayLocal());
  const [dateTouched, setDateTouched] = useState(false);
  const [reportFor, setReportFor] = useState(null);
  const [withdrawFor, setWithdrawFor] = useState(null);

  const { data, isLoading } = useQuery({
    queryKey: ['sync-batches'],
    queryFn: () => client.get('sync-batches/').then((res) => res.data),
    refetchInterval: (query) => {
      const rows = query.state.data ?? [];
      return rows.some((row) => ACTIVE_STATUSES.includes(row.status)) ? 2000 : false;
    },
  });

  const { data: baselineStatus } = useQuery({
    queryKey: ['baseline-status'],
    queryFn: () => client.get('sync-batches/baseline_status/').then((res) => res.data),
    refetchInterval: 3000,
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['sync-batches'] });
    queryClient.invalidateQueries({ queryKey: ['baseline-status'] });
    queryClient.invalidateQueries({ queryKey: ['diff-summary'] });
    queryClient.invalidateQueries({ queryKey: ['diff-records'] });
    queryClient.invalidateQueries({ queryKey: ['known-differences'] });
  };

  const send = (path) => (file) => {
    const archive = looksLikeArchive(file);
    if (!archive && !dumpDate) {
      // Same shape as a server refusal, so it is shown the same way.
      return Promise.reject({ response: { status: 400, data: { error: 'Enter the date this dump was taken: a .sql file does not record it.' } } });
    }
    const formData = new FormData();
    formData.append('file', file);
    // An archive's own date is used unless the person deliberately typed another one.
    if (dumpDate && (!archive || dateTouched)) formData.append('dump_date', dumpDate);
    return client.post(path, formData, { headers: { 'Content-Type': 'multipart/form-data' } });
  };
  const upload = useMutation({ mutationFn: send('sync-batches/upload/'), onSuccess: refresh });
  const setBaseline = useMutation({ mutationFn: send('sync-batches/set_baseline/'), onSuccess: refresh });
  const retry = useMutation({
    mutationFn: (id) => client.post(`sync-batches/${id}/retry/`),
    onSuccess: refresh,
    onError: (error) => notifications.show({ title: 'Could not retry', message: errorText(error), color: 'red' }),
  });

  const baselineStatusKnown = baselineStatus !== undefined;
  const baselineIsEmpty = baselineStatus?.is_empty === true;
  const rows = data ?? [];
  const held = rows.find((row) => row.status === 'needs_confirmation');
  const latestReviewable = rows.find((row) => row.batch_type === 'diff' && row.status === 'diffed');
  const dateOk = !dumpDate || dumpDate <= todayLocal(); // empty is fine for archives; the server checks .sql files

  return (
    <>
      <Group justify="space-between" mb="md" align="flex-end">
        <Title order={3}>Uploads</Title>
        {isAdmin && baselineStatusKnown && (
          <Group gap="sm" align="flex-end">
            <TextInput
              type="date"
              label="Dump taken on"
              description=".dump files carry their own date; type one for .sql"
              size="xs"
              value={dumpDate}
              max={todayLocal()}
              onChange={(e) => { setDumpDate(e.currentTarget.value); setDateTouched(true); }}
              error={dateOk ? null : 'The date cannot be in the future'}
            />
            {baselineIsEmpty ? (
              <FileButton onChange={(file) => file && setBaseline.mutate(file)} accept={ACCEPTED_FILES}>
                {(props) => <Button {...props} color="blue" disabled={!dateOk} loading={setBaseline.isPending}>Set Baseline</Button>}
              </FileButton>
            ) : (
              <FileButton onChange={(file) => file && upload.mutate(file)} accept={ACCEPTED_FILES}>
                {(props) => <Button {...props} disabled={!dateOk} loading={upload.isPending}>Upload dump</Button>}
              </FileButton>
            )}
          </Group>
        )}
      </Group>
      {!isAdmin && (
        <Text c="dimmed" size="sm" mb="md">Only admins can upload dumps. You can follow their progress here.</Text>
      )}
      {isAdmin && baselineIsEmpty && (
        <Alert color="blue" mb="md">
          The baseline is empty. Use <strong>Set Baseline</strong> to load your first dump directly as the
          trusted starting point -- no categorized tables needed yet, and nothing to compare against.
          Once set, use <strong>Upload dump</strong> for every sync after this.
        </Alert>
      )}
      {held && (
        <Alert color="orange" mb="md" title="An upload is waiting for a decision">
          <Text size="sm" mb="xs">
            &quot;{held.source_filename}&quot; looked unusual, so it was held before reaching review. New uploads are paused until it is confirmed or discarded.
          </Text>
          <Button size="xs" color="orange" onClick={() => setReportFor(held.id)}>
            {isAdmin ? 'Review and decide' : 'View report'}
          </Button>
        </Alert>
      )}
      {(upload.isError || setBaseline.isError) && (
        <Alert color="red" mb="md" title="This file was not accepted">
          {errorText(upload.error ?? setBaseline.error)}
        </Alert>
      )}
      {isLoading ? (
        <TableSkeleton />
      ) : rows.length === 0 ? (
        <EmptyState icon={UploadSimple} title="No dumps uploaded yet">
          {isAdmin ? 'Choose a dump file (.dump or .sql). For a .sql file, also set the date it was taken.' : 'Uploads from admins will appear here.'}
        </EmptyState>
      ) : (
        <Table striped withTableBorder>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>File</Table.Th>
              <Table.Th>Type</Table.Th>
              <Table.Th>Dump date</Table.Th>
              <Table.Th>Uploaded by</Table.Th>
              <Table.Th>Uploaded at</Table.Th>
              <Table.Th>Status</Table.Th>
              <Table.Th>Result</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.map((row) => {
              const status = BATCH_STATUS[row.status] ?? { label: row.status, tone: 'neutral' };
              const hasReport = row.batch_type === 'diff'
                && ((row.preflight?.warnings ?? []).length > 0 || (row.preflight?.info ?? []).length > 0);
              return (
                <Table.Tr key={row.id}>
                  <Table.Td>{row.source_filename}</Table.Td>
                  <Table.Td>
                    <Badge color={row.batch_type === 'seed_baseline' ? 'blue' : 'gray'}>
                      {TYPE_LABELS[row.batch_type] ?? row.batch_type}
                    </Badge>
                  </Table.Td>
                  <Table.Td>{formatDate(row.dump_date ? `${row.dump_date}T00:00` : null)}</Table.Td>
                  <Table.Td>{row.uploaded_by}</Table.Td>
                  <Table.Td>{formatDateTime(row.uploaded_at)}</Table.Td>
                  <Table.Td><StatusBadge tone={status.tone}>{status.label}</StatusBadge></Table.Td>
                  <Table.Td>
                    <Text size="xs">{summaryText(row)}</Text>
                    {row.error_message && <Text size="xs" c="red">{row.error_message}</Text>}
                  </Table.Td>
                  <Table.Td>
                    <Group gap="xs" wrap="nowrap">
                      {(hasReport || row.status === 'needs_confirmation') && (
                        <Button size="xs" variant="subtle" onClick={() => setReportFor(row.id)}>Report</Button>
                      )}
                      {isAdmin && row.status === 'failed' && row.batch_type === 'diff' && (
                        <Button
                          size="xs"
                          variant="light"
                          loading={retry.isPending && retry.variables === row.id}
                          onClick={() => retry.mutate(row.id)}
                        >
                          Retry
                        </Button>
                      )}
                      {isAdmin && latestReviewable?.id === row.id && (
                        <Button size="xs" variant="light" color="red" onClick={() => setWithdrawFor(row.id)}>Withdraw</Button>
                      )}
                    </Group>
                  </Table.Td>
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table>
      )}
      {/* key remounts so the note box never carries text from another upload */}
      <ReportModal
        key={`report-${reportFor}`}
        batch={rows.find((row) => row.id === reportFor)}
        opened={reportFor !== null}
        onClose={() => setReportFor(null)}
        canDecide={isAdmin}
        onChanged={refresh}
      />
      <WithdrawModal
        key={`withdraw-${withdrawFor}`}
        batch={rows.find((row) => row.id === withdrawFor)}
        opened={withdrawFor !== null}
        onClose={() => setWithdrawFor(null)}
        onChanged={refresh}
      />
    </>
  );
}
