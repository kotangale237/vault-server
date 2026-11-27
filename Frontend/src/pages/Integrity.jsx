import { Alert, Button, Code, Group, List, Table, Tabs, Text, Title } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';

import { useAuth } from '../api/auth';
import client from '../api/client';
import { parseDownloadFilename, saveBlob } from '../api/download';
import { errorMessage } from '../api/errors';
import { formatDateTime } from '../ui/format';
import { INTEGRITY_STATUS } from '../ui/labels';
import StatusBadge from '../ui/StatusBadge';
import usePageTitle from '../ui/usePageTitle';
import BaselineRows from './baseline/BaselineRows';
import BaselineTables from './baseline/BaselineTables';

function CheckBadge({ status }) {
  const { label, tone } = INTEGRITY_STATUS[status] ?? { label: status, tone: 'neutral' };
  return <StatusBadge tone={tone}>{label}</StatusBadge>;
}

const errorText = (error) => errorMessage(error);

function Findings({ check }) {
  const tables = check.details?.tables_with_differences ?? [];
  const gone = check.details?.tables_missing_from_baseline ?? [];
  return (
    <Alert color="red" title="The baseline no longer matches what Vault wrote" mb="md">
      <Text size="sm" mb="xs">
        These changes were not made through Vault&apos;s review process. Treat them as a possible breach
        until explained.
      </Text>
      <List size="sm" spacing="xs">
        {tables.map((t) => (
          <List.Item key={t.table}>
            <strong>{t.table}</strong>: {t.unexpected_rows} unexpected row(s), {t.missing_rows} missing row(s)
            {t.unexpected_samples?.length > 0 && (
              <Code block mt={4} style={{ maxHeight: 160, overflow: 'auto' }}>
                {JSON.stringify(t.unexpected_samples, null, 2)}
              </Code>
            )}
          </List.Item>
        ))}
        {gone.map((name) => (
          <List.Item key={name}><strong>{name}</strong>: table is gone from the baseline</List.Item>
        ))}
      </List>
    </Alert>
  );
}

export default function Integrity() {
  usePageTitle('Integrity');
  const queryClient = useQueryClient();
  const { isAdmin, canVote } = useAuth();
  const [isExporting, setIsExporting] = useState(false);
  // Admins also get a read-only look at the baseline's data; where they are in it lives in the address.
  const [params, setParams] = useSearchParams();
  const tab = isAdmin && params.get('tab') === 'browse' ? 'browse' : 'checks';
  const browsedTable = params.get('table');

  const { data: status } = useQuery({
    queryKey: ['integrity-status'],
    queryFn: () => client.get('integrity/status/').then((res) => res.data),
    refetchInterval: (query) => (query.state.data?.latest?.status === 'running' ? 2000 : 15000),
  });

  const { data: checks } = useQuery({
    queryKey: ['integrity-checks'],
    queryFn: () => client.get('integrity/').then((res) => res.data),
    refetchInterval: status?.latest?.status === 'running' ? 2000 : false,
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['integrity-status'] });
    queryClient.invalidateQueries({ queryKey: ['integrity-checks'] });
  };

  const verify = useMutation({
    mutationFn: () => client.post('integrity/verify/'),
    onSuccess: refresh,
  });
  const initialize = useMutation({
    mutationFn: () => client.post('integrity/initialize/'),
    onSuccess: refresh,
  });

  const exportBaseline = async () => {
    setIsExporting(true);
    try {
      const response = await client.post('sync-batches/export_baseline/', {}, { responseType: 'blob' });
      const filename = parseDownloadFilename(response.headers['content-disposition']) ?? 'fusion_export.sql';
      saveBlob(new Blob([response.data], { type: 'application/sql' }), filename);
      notifications.show({ title: 'Baseline exported', message: `${filename} downloaded.`, color: 'green' });
    } catch (error) {
      notifications.show({ title: 'Export failed', message: errorMessage(error, 'Could not export baseline.'), color: 'red' });
    } finally {
      setIsExporting(false);
    }
  };

  const latest = status?.latest;
  const running = latest?.status === 'running';
  const needsLedger = isAdmin && status && !status.baseline_empty && !status.ledger_initialized;

  const checksPanel = (
    <>
      <Text size="sm" c="dimmed" mb="md">
        Vault keeps a signed fingerprint of every baseline row, updated only when an approved change is applied.
        Verifying re-reads the baseline and flags anything that was added, edited or removed some other way.
        Admins can also export the baseline as a SQL file.
      </Text>

      {status?.baseline_empty && (
        <Alert color="blue" mb="md">The baseline is empty. Set the baseline first on the Uploads page.</Alert>
      )}

      {needsLedger && (
        <Alert color="yellow" title="No integrity ledger yet" mb="md">
          <Text size="sm" mb="sm">
            This baseline was loaded before integrity tracking existed. Initialising records its{' '}
            <strong>current</strong> contents as the trusted starting point, so only do this if you are confident
            the baseline is correct right now. It can be done once; it cannot be redone later.
          </Text>
          <Button color="yellow" onClick={() => initialize.mutate()} loading={initialize.isPending}>
            Initialise ledger from current baseline
          </Button>
        </Alert>
      )}

      {(verify.isError || initialize.isError) && (
        <Text c="red" size="sm" mb="sm">{errorText(verify.error ?? initialize.error)}</Text>
      )}

      {latest?.status === 'tampered' && <Findings check={latest} />}
      {latest?.status === 'ok' && (
        <Alert color="green" mb="md">
          Last check {formatDateTime(latest.finished_at)}: all {latest.rows_checked} rows across{' '}
          {latest.tables_checked} tables match the ledger.
        </Alert>
      )}
      {latest?.status === 'error' && (
        <Alert color="orange" title="The last check could not run" mb="md">{latest.details?.error}</Alert>
      )}

      {(checks ?? []).length > 0 && (
        <>
          <Title order={5} mb="xs">Recent checks</Title>
          <Table striped withTableBorder>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Started</Table.Th>
                <Table.Th>By</Table.Th>
                <Table.Th>Result</Table.Th>
                <Table.Th>Tables</Table.Th>
                <Table.Th>Rows</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {checks.slice(0, 20).map((row) => (
                <Table.Tr key={row.id}>
                  <Table.Td>{formatDateTime(row.started_at)}</Table.Td>
                  <Table.Td>{row.triggered_by ?? 'Scheduled'}</Table.Td>
                  <Table.Td><CheckBadge status={row.status} /></Table.Td>
                  <Table.Td>{row.tables_checked}</Table.Td>
                  <Table.Td>{row.rows_checked}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </>
      )}
    </>
  );

  return (
    <>
      <Group justify="space-between" mb="md">
        <Title order={3}>Baseline Integrity</Title>
        <Group gap="xs">
          {isAdmin && !status?.baseline_empty && (
            <Button variant="light" onClick={exportBaseline} loading={isExporting}>
              Export baseline
            </Button>
          )}
          {status?.ledger_initialized && canVote && (
            <Button onClick={() => verify.mutate()} loading={verify.isPending || running} disabled={running}>
              Verify now
            </Button>
          )}
        </Group>
      </Group>

      {isAdmin ? (
        <Tabs value={tab} onChange={(value) => setParams(value === 'browse' ? { tab: 'browse' } : {})} keepMounted={false}>
          <Tabs.List mb="md">
            <Tabs.Tab value="checks">Integrity checks</Tabs.Tab>
            <Tabs.Tab value="browse">Browse baseline</Tabs.Tab>
          </Tabs.List>
          <Tabs.Panel value="checks">{checksPanel}</Tabs.Panel>
          <Tabs.Panel value="browse">
            {browsedTable ? (
              <BaselineRows key={browsedTable} table={browsedTable} onBack={() => setParams({ tab: 'browse' })} />
            ) : (
              <BaselineTables onOpen={(name) => setParams({ tab: 'browse', table: name })} />
            )}
          </Tabs.Panel>
        </Tabs>
      ) : checksPanel}
    </>
  );
}
