import { Alert, Badge, Button, FileButton, Group, Table, Text, Title } from '@mantine/core';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import client from '../api/client';

const ACTIVE_STATUSES = ['pending', 'staging', 'diffing'];
const TYPE_LABELS = { diff: 'Compare', seed_baseline: 'Set Baseline' };

export default function Uploads() {
  const queryClient = useQueryClient();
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

  const upload = useMutation({
    mutationFn: (file) => {
      const formData = new FormData();
      formData.append('file', file);
      return client.post('sync-batches/upload/', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['sync-batches'] }),
  });

  const setBaseline = useMutation({
    mutationFn: (file) => {
      const formData = new FormData();
      formData.append('file', file);
      return client.post('sync-batches/set_baseline/', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['sync-batches'] });
      queryClient.invalidateQueries({ queryKey: ['baseline-status'] });
    },
  });

  const baselineStatusKnown = baselineStatus !== undefined;
  const baselineIsEmpty = baselineStatus?.is_empty === true;

  return (
    <>
      <Group justify="space-between" mb="md">
        <Title order={3}>Uploads</Title>
        <Group gap="sm">
          {baselineStatusKnown && baselineIsEmpty && (
            <FileButton onChange={(file) => file && setBaseline.mutate(file)} accept=".sql">
              {(props) => <Button {...props} color="blue" loading={setBaseline.isPending}>Set Baseline</Button>}
            </FileButton>
          )}
          {baselineStatusKnown && !baselineIsEmpty && (
            <FileButton onChange={(file) => file && upload.mutate(file)} accept=".sql">
              {(props) => <Button {...props} loading={upload.isPending}>Upload dump</Button>}
            </FileButton>
          )}
        </Group>
      </Group>
      {baselineIsEmpty && (
        <Alert color="blue" mb="md">
          The baseline is empty. Use <strong>Set Baseline</strong> to load your first dump directly as the
          trusted starting point -- no categorized tables needed yet, and nothing to compare against.
          Once set, use <strong>Upload dump</strong> for every sync after this.
        </Alert>
      )}
      {(upload.isError || setBaseline.isError) && (
        <Text c="red" size="sm" mb="sm">That failed. Check the file and try again.</Text>
      )}
      {isLoading ? (
        <Text c="dimmed">Loading...</Text>
      ) : (data ?? []).length === 0 ? (
        <Text c="dimmed">No dumps uploaded yet.</Text>
      ) : (
        <Table striped withTableBorder>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>File</Table.Th>
              <Table.Th>Type</Table.Th>
              <Table.Th>Uploaded by</Table.Th>
              <Table.Th>Uploaded at</Table.Th>
              <Table.Th>Status</Table.Th>
              <Table.Th>Error</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {data.map((row) => (
              <Table.Tr key={row.id}>
                <Table.Td>{row.source_filename}</Table.Td>
                <Table.Td>
                  <Badge color={row.batch_type === 'seed_baseline' ? 'blue' : 'gray'}>
                    {TYPE_LABELS[row.batch_type] ?? row.batch_type}
                  </Badge>
                </Table.Td>
                <Table.Td>{row.uploaded_by}</Table.Td>
                <Table.Td>{new Date(row.uploaded_at).toLocaleString()}</Table.Td>
                <Table.Td>{row.status}</Table.Td>
                <Table.Td><Text size="xs" c="red">{row.error_message}</Text></Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
    </>
  );
}
