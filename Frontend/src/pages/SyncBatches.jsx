import { Table, Text, Title } from '@mantine/core';
import { useQuery } from '@tanstack/react-query';

import client from '../api/client';

export default function SyncBatches() {
  const { data, isLoading } = useQuery({
    queryKey: ['sync-batches'],
    queryFn: () => client.get('sync-batches/').then((res) => res.data),
  });

  return (
    <>
      <Title order={3} mb="md">Sync Batches</Title>
      {isLoading ? (
        <Text c="dimmed">Loading...</Text>
      ) : (data ?? []).length === 0 ? (
        <Text c="dimmed">No dumps uploaded yet. The upload pipeline isn't built yet.</Text>
      ) : (
        <Table striped withTableBorder>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>File</Table.Th>
              <Table.Th>Uploaded by</Table.Th>
              <Table.Th>Uploaded at</Table.Th>
              <Table.Th>Status</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {data.map((row) => (
              <Table.Tr key={row.id}>
                <Table.Td>{row.source_filename}</Table.Td>
                <Table.Td>{row.uploaded_by}</Table.Td>
                <Table.Td>{new Date(row.uploaded_at).toLocaleString()}</Table.Td>
                <Table.Td>{row.status}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
    </>
  );
}
