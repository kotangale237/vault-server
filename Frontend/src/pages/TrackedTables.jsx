import { Badge, Button, Group, Modal, Select, Table, TagsInput, Text, TextInput, Textarea, Title } from '@mantine/core';
import { useForm } from '@mantine/form';
import { useDisclosure } from '@mantine/hooks';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import client from '../api/client';

const TIER_COLORS = { critical: 'red', review_optional: 'yellow', routine: 'gray' };
const TIER_OPTIONS = [
  { value: 'critical', label: 'Critical' },
  { value: 'review_optional', label: 'Review-optional' },
  { value: 'routine', label: 'Routine' },
];

function useTrackedTables() {
  return useQuery({
    queryKey: ['tracked-tables'],
    queryFn: () => client.get('tracked-tables/').then((res) => res.data),
  });
}

function CreateTrackedTableModal({ opened, onClose }) {
  const queryClient = useQueryClient();
  const form = useForm({
    initialValues: { table_name: '', display_name: '', tier: 'review_optional', natural_key_columns: [], notes: '' },
  });

  const mutation = useMutation({
    mutationFn: (values) => client.post('tracked-tables/', values),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tracked-tables'] });
      form.reset();
      onClose();
    },
  });

  return (
    <Modal opened={opened} onClose={onClose} title="Track a new table">
      <form onSubmit={form.onSubmit((values) => mutation.mutate(values))}>
        <TextInput label="Table name (source Postgres table)" required mb="sm" {...form.getInputProps('table_name')} />
        <TextInput label="Display name" mb="sm" {...form.getInputProps('display_name')} />
        <Select label="Tier" data={TIER_OPTIONS} mb="sm" {...form.getInputProps('tier')} />
        <TagsInput
          label="Natural key columns"
          placeholder="Type a column name and press Enter"
          mb="sm"
          {...form.getInputProps('natural_key_columns')}
        />
        <Textarea label="Notes" mb="md" {...form.getInputProps('notes')} />
        {mutation.isError && <Text c="red" size="sm" mb="sm">Could not save. Check the fields above.</Text>}
        <Button type="submit" loading={mutation.isPending} fullWidth>Save</Button>
      </form>
    </Modal>
  );
}

export default function TrackedTables() {
  const { data, isLoading } = useTrackedTables();
  const [opened, { open, close }] = useDisclosure(false);

  return (
    <>
      <Group justify="space-between" mb="md">
        <Title order={3}>Tracked Tables</Title>
        <Button onClick={open}>Track a table</Button>
      </Group>
      {isLoading ? (
        <Text c="dimmed">Loading...</Text>
      ) : (
        <Table striped withTableBorder>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Table</Table.Th>
              <Table.Th>Tier</Table.Th>
              <Table.Th>Natural key</Table.Th>
              <Table.Th>Active</Table.Th>
              <Table.Th>Notes</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {(data ?? []).map((row) => (
              <Table.Tr key={row.id}>
                <Table.Td>
                  <Text fw={500}>{row.display_name || row.table_name}</Text>
                  <Text size="xs" c="dimmed">{row.table_name}</Text>
                </Table.Td>
                <Table.Td><Badge color={TIER_COLORS[row.tier]}>{row.tier}</Badge></Table.Td>
                <Table.Td>{row.natural_key_columns.join(', ')}</Table.Td>
                <Table.Td>{row.is_active ? 'Yes' : 'No'}</Table.Td>
                <Table.Td><Text size="sm" c="dimmed">{row.notes}</Text></Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
      <CreateTrackedTableModal opened={opened} onClose={close} />
    </>
  );
}
