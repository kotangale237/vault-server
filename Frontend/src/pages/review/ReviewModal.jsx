import { Badge, Button, Group, Modal, Table, Text, Textarea } from '@mantine/core';
import { ArrowLeft, ArrowRight } from '@phosphor-icons/react';
import { useMutation } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { useAuth } from '../../api/auth';
import client from '../../api/client';
import { errorMessage } from '../../api/errors';
import { formatDateTime } from '../../ui/format';
import FileValue from './FileValue';
import { asText, cellStyle, DECISION_LABELS, isBinary, keyText, resolutionActions } from './shared';
import ValueText from './ValueText';

const fixedTable = { tableLayout: 'fixed', width: '100%' };

// One value in the window: a file gets a viewer, anything else is text.
function Value({ record, side, field, value, ...textProps }) {
  if (isBinary(value)) {
    return <FileValue url={`diff-records/${record.id}/file/`} params={{ side, column: field }} column={field} info={value} />;
  }
  return <ValueText value={value} expandable {...textProps} />;
}

function FieldList({ record, side }) {
  const value = side === 'old' ? record.old_value : record.new_value;
  if (!value) return <Text c="dimmed" size="sm">(none)</Text>;
  return (
    <Table withTableBorder verticalSpacing={4} style={fixedTable}>
      <Table.Tbody>
        {Object.entries(value).map(([field, val]) => (
          <Table.Tr key={field}>
            <Table.Td w={180}><Text size="sm" fw={600} style={cellStyle}>{field}</Text></Table.Td>
            <Table.Td><Value record={record} side={side} field={field} value={val} /></Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  );
}

function ConflictComparison({ record }) {
  const { old_value: oldValue, new_value: newValue } = record;
  const fields = Array.from(new Set([...Object.keys(oldValue ?? {}), ...Object.keys(newValue ?? {})]));
  // The server decides what counts as changed (a column missing on one side and null on the other does not).
  const changedFields = new Set(record.changed_fields ?? fields.filter((f) => asText(oldValue?.[f]) !== asText(newValue?.[f])));
  return (
    <Table withTableBorder verticalSpacing={4} style={fixedTable}>
      <Table.Thead>
        <Table.Tr>
          <Table.Th w={140}>Field</Table.Th>
          <Table.Th>Baseline (old)</Table.Th>
          <Table.Th>Upload (new)</Table.Th>
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {fields.map((field) => {
          const changed = changedFields.has(field);
          return (
            <Table.Tr key={field} bg={changed ? 'yellow.0' : undefined}>
              <Table.Td><Text size="sm" fw={600} style={cellStyle}>{field}</Text></Table.Td>
              <Table.Td><Value record={record} side="old" field={field} value={oldValue?.[field]} c={changed ? 'red' : undefined} /></Table.Td>
              <Table.Td>
                <Value record={record} side="new" field={field} value={newValue?.[field]} c={changed ? 'green' : undefined} fw={changed ? 700 : 400} />
                {isBinary(oldValue?.[field]) && isBinary(newValue?.[field]) && (
                  <Badge mt={6} variant="light" color={changed ? 'red' : 'green'}>
                    {changed ? 'Different from the baseline' : 'Identical to the baseline'}
                  </Badge>
                )}
              </Table.Td>
            </Table.Tr>
          );
        })}
      </Table.Tbody>
    </Table>
  );
}

// A decision alone never applies anything: it takes two different people independently recording the
// same decision (see _cast_vote on the backend). Decisions are visible, not blind: whoever decides
// second sees what the first person picked.
function DecisionsList({ decisions, currentUsername }) {
  if (!decisions || decisions.length === 0) {
    return <Text c="dimmed" size="sm">No decisions yet.</Text>;
  }
  return (
    <Table withTableBorder verticalSpacing={4} style={fixedTable}>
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

// Everything that belongs to one change. Keyed by the change's id, so stepping to another change starts clean.
function ReviewBody({ record, onResolved, currentUsername }) {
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

  const shown = liveRecord ?? record;
  const myVote = (shown.decisions ?? []).find((d) => d.actor === currentUsername);
  const myDecision = myVote?.decision ?? null;

  return (
    <>
      <Group mb="md" gap="xs">
        <Badge color="gray">{shown.batch_filename}</Badge>
        <Badge>{shown.change_type}</Badge>
        {shown.is_disputed && <Badge color="red">Disputed</Badge>}
        {shown.resolved_at && <Badge color="green" variant="light">Decided {formatDateTime(shown.resolved_at)}</Badge>}
      </Group>

      {shown.change_type === 'conflict' ? (
        <ConflictComparison record={shown} />
      ) : (
        <FieldList record={shown} side={shown.change_type === 'missing' ? 'old' : 'new'} />
      )}

      <Text fw={600} size="sm" mt="md" mb={4}>Approval required: {Math.max(0, (shown.decisions ?? []).length)} of 2 people have decided</Text>
      <DecisionsList decisions={shown.decisions} currentUsername={currentUsername} />

      {outcome === 'disputed' && (
        <Text c="red" size="sm" mt="sm">The two decisions disagree, so nothing has been applied. One person can change their decision to settle it.</Text>
      )}
      {outcome === 'awaiting_second' && (
        <Text c="blue" size="sm" mt="sm">Your decision is recorded. A second person must make the same decision before the change is applied.</Text>
      )}
      {outcome === 'applied' && (
        <Text c="green" size="sm" mt="sm">Two people made the same decision. The change has been applied to the baseline.</Text>
      )}

      {canVote && shown.status === 'pending' && (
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
        <Text c="dimmed" size="sm" mt="md">Resolved -- no further action needed.</Text>
      )}
    </>
  );
}

// Left and right arrow keys step between changes -- unless the person is typing a note.
function useArrowKeys(opened, nav) {
  useEffect(() => {
    if (!opened || !nav) return undefined;
    const onKey = (event) => {
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      const tag = event.target?.tagName;
      if (tag === 'TEXTAREA' || tag === 'INPUT') return;
      if (document.querySelector('[data-file-preview]')) return; // a file is open on top; leave the keys to it
      if (event.key === 'ArrowRight' && nav.hasNext) { event.preventDefault(); nav.go(1); }
      if (event.key === 'ArrowLeft' && nav.hasPrev) { event.preventDefault(); nav.go(-1); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [opened, nav]);
}

export default function ReviewModal({ record, opened, onClose, onResolved, currentUsername, nav }) {
  useArrowKeys(opened, nav);
  if (!record) return null;

  return (
    <Modal opened={opened} onClose={onClose} title={`${record.tracked_table_name}: ${keyText(record)}`} size="lg">
      {nav && nav.total > 1 && (
        <>
          <Group justify="space-between" wrap="nowrap" mb={4}>
            <Button variant="default" size="xs" leftSection={<ArrowLeft size={14} />} disabled={!nav.hasPrev} onClick={() => nav.go(-1)}>
              Previous
            </Button>
            <Text size="sm" aria-live="polite">{nav.index} of {nav.total} on this page</Text>
            <Button variant="default" size="xs" rightSection={<ArrowRight size={14} />} disabled={!nav.hasNext} onClick={() => nav.go(1)}>
              Next
            </Button>
          </Group>
          <Text size="xs" c="dimmed" ta="center" mb="md">The left and right arrow keys also move between changes.</Text>
        </>
      )}
      <ReviewBody key={record.id} record={record} onResolved={onResolved} currentUsername={currentUsername} />
    </Modal>
  );
}
