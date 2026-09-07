import { Badge, Button, Group, Table, Text, Title } from '@mantine/core';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import client from '../api/client';

const CHANGE_LABELS = { new: 'New', conflict: 'Conflict', missing: 'Missing' };
const TIER_COLORS = { critical: 'red', review_optional: 'yellow', routine: 'gray' };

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
  return [{ status: 'accepted', label: 'Accept', color: 'green' }];
}

export default function DiffReview() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ['diff-records'],
    queryFn: () => client.get('diff-records/?status=pending').then((res) => res.data),
  });

  const resolve = useMutation({
    mutationFn: ({ id, status }) => client.post(`diff-records/${id}/resolve/`, { status }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['diff-records'] }),
  });

  return (
    <>
      <Title order={3} mb="md">Diff Review</Title>
      {isLoading ? (
        <Text c="dimmed">Loading...</Text>
      ) : (data ?? []).length === 0 ? (
        <Text c="dimmed">No pending diffs. The diff engine isn't built yet -- this list will populate once a sync batch runs.</Text>
      ) : (
        <Table striped withTableBorder>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Table</Table.Th>
              <Table.Th>Tier</Table.Th>
              <Table.Th>Change</Table.Th>
              <Table.Th>Key</Table.Th>
              <Table.Th>Old value</Table.Th>
              <Table.Th>New value</Table.Th>
              <Table.Th>Actions</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {data.map((row) => (
              <Table.Tr key={row.id}>
                <Table.Td>{row.tracked_table_name}</Table.Td>
                <Table.Td><Badge color={TIER_COLORS[row.tier_at_diff_time]}>{row.tier_at_diff_time}</Badge></Table.Td>
                <Table.Td>{CHANGE_LABELS[row.change_type]}</Table.Td>
                <Table.Td><Text size="xs">{JSON.stringify(row.natural_key)}</Text></Table.Td>
                <Table.Td><Text size="xs">{JSON.stringify(row.old_value)}</Text></Table.Td>
                <Table.Td><Text size="xs">{JSON.stringify(row.new_value)}</Text></Table.Td>
                <Table.Td>
                  <Group gap="xs">
                    {resolutionActions(row.change_type).map((action) => (
                      <Button
                        key={action.status}
                        size="xs"
                        color={action.color}
                        loading={resolve.isPending}
                        onClick={() => resolve.mutate({ id: row.id, status: action.status })}
                      >
                        {action.label}
                      </Button>
                    ))}
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
    </>
  );
}
