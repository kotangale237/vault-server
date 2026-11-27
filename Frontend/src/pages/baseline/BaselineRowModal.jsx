import { Alert, Badge, Group, Loader, Modal, Table, Text } from '@mantine/core';
import { useQuery } from '@tanstack/react-query';

import client from '../../api/client';
import { errorMessage } from '../../api/errors';
import { formatDateTime } from '../../ui/format';
import FileValue from '../review/FileValue';
import { asText, cellStyle, DECISION_LABELS, isBinary } from '../review/shared';
import ValueText from '../review/ValueText';

const fixedTable = { tableLayout: 'fixed', width: '100%' };
const KIND = { new: 'New', conflict: 'Conflict', missing: 'Missing' };

function Field({ table, ctid, name, value }) {
  if (isBinary(value)) {
    return <FileValue url="baseline/file/" params={{ table, ctid, column: name }} column={name} info={value} />;
  }
  if (value === null) return <Text size="sm" c="dimmed" fs="italic">null</Text>;
  return <ValueText value={value} expandable />;
}

// One whole row of the baseline, and what has been decided about it. Opening it is recorded in the Audit Log.
export default function BaselineRowModal({ table, ctid, onClose }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ['baseline-row', table, ctid],
    queryFn: () => client.get('baseline/row/', { params: { table, ctid } }).then((res) => res.data),
    enabled: !!ctid,
    gcTime: 0,            // every opening asks again, so every opening is on record
    staleTime: 0,
    refetchOnWindowFocus: false,
    retry: false,
  });

  const keyText = (data?.key_columns ?? []).map((c) => `${c} = ${asText(data.values[c])}`).join(', ');

  return (
    <Modal opened={!!ctid} onClose={onClose} title={`${table}${keyText ? `: ${keyText}` : ''}`} size="lg">
      {isLoading && <Loader size="sm" />}
      {error && <Alert color="red">{errorMessage(error, 'Could not open this row.')}</Alert>}
      {data && (
        <>
          <Table withTableBorder verticalSpacing={4} style={fixedTable}>
            <Table.Tbody>
              {data.columns.map((col) => (
                <Table.Tr key={col.name}>
                  <Table.Td w={190}>
                    <Text size="sm" fw={600} style={cellStyle}>{col.name}</Text>
                    <Text size="xs" c="dimmed">{col.type}</Text>
                  </Table.Td>
                  <Table.Td><Field table={table} ctid={ctid} name={col.name} value={data.values[col.name] ?? null} /></Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>

          <Text fw={600} size="sm" mt="md" mb={4}>History in Review</Text>
          {data.history.length === 0 ? (
            <Text size="sm" c="dimmed">No decision has been made about this row. It is as it was when the baseline was set.</Text>
          ) : (
            <Table withTableBorder verticalSpacing={4}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Decided</Table.Th>
                  <Table.Th>Kind</Table.Th>
                  <Table.Th>Outcome</Table.Th>
                  <Table.Th>By</Table.Th>
                  <Table.Th>Note</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.history.map((entry) => {
                  const outcome = DECISION_LABELS[entry.status] ?? { color: 'gray', label: entry.status };
                  return (
                    <Table.Tr key={entry.id}>
                      <Table.Td><Text size="xs">{formatDateTime(entry.resolved_at)}</Text></Table.Td>
                      <Table.Td><Text size="xs">{KIND[entry.change_type] ?? entry.change_type}</Text></Table.Td>
                      <Table.Td><Badge color={outcome.color} variant="light">{outcome.label}</Badge></Table.Td>
                      <Table.Td><Text size="xs">{entry.decided_by.join(' and ')}</Text></Table.Td>
                      <Table.Td><Text size="xs" c="dimmed" style={cellStyle}>{entry.note}</Text></Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          )}
          <Group justify="flex-end" mt="sm"><Text size="xs" c="dimmed">Read-only</Text></Group>
        </>
      )}
    </Modal>
  );
}
