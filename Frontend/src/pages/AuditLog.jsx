import { Table, Text, Title } from '@mantine/core';
import { useQuery } from '@tanstack/react-query';

import client from '../api/client';

export default function AuditLog() {
  const { data, isLoading } = useQuery({
    queryKey: ['audit-log'],
    queryFn: () => client.get('audit-log/').then((res) => res.data),
  });

  return (
    <>
      <Title order={3} mb="md">Audit Log</Title>
      {isLoading ? (
        <Text c="dimmed">Loading...</Text>
      ) : (
        <Table striped withTableBorder>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Time</Table.Th>
              <Table.Th>Actor</Table.Th>
              <Table.Th>Action</Table.Th>
              <Table.Th>Details</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {(data ?? []).map((row) => (
              <Table.Tr key={row.id}>
                <Table.Td>{new Date(row.timestamp).toLocaleString()}</Table.Td>
                <Table.Td>{row.actor}</Table.Td>
                <Table.Td>{row.action}</Table.Td>
                <Table.Td><Text size="xs">{JSON.stringify(row.details)}</Text></Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
    </>
  );
}
