import { Badge, Button, Group, Modal, Pagination, Select, Table, TagsInput, Text, TextInput, Textarea, Title } from '@mantine/core';
import { useForm } from '@mantine/form';
import { useDisclosure } from '@mantine/hooks';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Table as TableIcon } from '@phosphor-icons/react';
import { useEffect, useState } from 'react';

import { useAuth } from '../api/auth';
import client from '../api/client';
import EmptyState from '../ui/EmptyState';
import TableSkeleton from '../ui/TableSkeleton';
import usePageTitle from '../ui/usePageTitle';
import TierManagePopover from '../components/TierManagePopover';
import TierTabs from '../components/TierTabs';

function useTiers() {
  return useQuery({ queryKey: ['tiers'], queryFn: () => client.get('tiers/').then((res) => res.data) });
}

function useTrackedTables() {
  return useQuery({ queryKey: ['tracked-tables'], queryFn: () => client.get('tracked-tables/').then((res) => res.data) });
}

function EditTableModal({ table, tiers, opened, onClose }) {
  const queryClient = useQueryClient();
  const form = useForm({
    initialValues: {
      display_name: table?.display_name ?? '',
      tier: table ? String(table.tier) : '',
      natural_key_columns: table?.natural_key_columns ?? [],
      ignored_columns: table?.ignored_columns ?? [],
      notes: table?.notes ?? '',
    },
  });

  useEffect(() => {
    if (table) {
      form.setValues({
        display_name: table.display_name ?? '',
        tier: String(table.tier),
        natural_key_columns: table.natural_key_columns ?? [],
        ignored_columns: table.ignored_columns ?? [],
        notes: table.notes ?? '',
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [table?.id]);

  const save = useMutation({
    mutationFn: (values) => client.patch(`tracked-tables/${table.id}/`, {
      ...values,
      tier: Number(values.tier),
    }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tracked-tables'] });
      onClose();
    },
  });

  if (!table) return null;

  return (
    <Modal opened={opened} onClose={onClose} title={table.table_name} size="lg">
      <form onSubmit={form.onSubmit((values) => save.mutate(values))}>
        <TextInput label="Display name" mb="sm" {...form.getInputProps('display_name')} />
        <Select
          label="Tier"
          data={tiers.map((t) => ({ value: String(t.id), label: t.name }))}
          mb="sm"
          {...form.getInputProps('tier')}
        />
        <TagsInput
          label="Natural key columns"
          description="How to identify the same row across systems. Leave empty to fall back to whole-row identity (less precise: any edit looks like a delete+insert)."
          placeholder="Type a column name and press Enter"
          mb="sm"
          {...form.getInputProps('natural_key_columns')}
        />
        <TagsInput
          label="Ignored columns"
          description="Excluded from comparison and inserts -- typically the table's own surrogate id"
          placeholder="Type a column name and press Enter"
          mb="sm"
          {...form.getInputProps('ignored_columns')}
        />
        <Textarea label="Notes" mb="md" {...form.getInputProps('notes')} />
        {save.isError && <Text c="red" size="sm" mb="sm">Could not save. Check the fields above.</Text>}
        <Button type="submit" loading={save.isPending} fullWidth>Save</Button>
      </form>
    </Modal>
  );
}

const PAGE_SIZE = 25;

function TierPanel({ tier, tiers, tables, search }) {
  const queryClient = useQueryClient();
  const { isAdmin } = useAuth();
  const [page, setPage] = useState(1);
  const [editingTable, setEditingTable] = useState(null);
  const [editOpened, { open: openEdit, close: closeEdit }] = useDisclosure(false);

  const moveTable = useMutation({
    mutationFn: ({ id, tierId }) => client.patch(`tracked-tables/${id}/`, { tier: tierId }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['tracked-tables'] }),
  });

  const filtered = tables.filter((t) =>
    !search.trim() || t.table_name.toLowerCase().includes(search.trim().toLowerCase()));
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount);
  const paged = filtered.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);

  useEffect(() => {
    setPage(1);
  }, [search]);

  return (
    <>
      {tables.length === 0 ? (
        <EmptyState icon={TableIcon} title="No tables in this tier">
          Move a table here from another tier, or new tables found in the baseline appear in the first tier.
        </EmptyState>
      ) : (
        <Table striped withTableBorder>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Table</Table.Th>
              <Table.Th>Natural key</Table.Th>
              {isAdmin && <Table.Th>Move to</Table.Th>}
              {isAdmin && <Table.Th>Actions</Table.Th>}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {paged.map((table) => (
              <Table.Tr key={table.id}>
                <Table.Td>
                  <Text fw={500}>{table.display_name || table.table_name}</Text>
                  {table.display_name && <Text size="xs" c="dimmed">{table.table_name}</Text>}
                </Table.Td>
                <Table.Td>
                  {table.natural_key_columns.length > 0 ? (
                    table.natural_key_columns.join(', ')
                  ) : (
                    <Badge color="gray" variant="light">No key set -- uses whole row</Badge>
                  )}
                </Table.Td>
                {isAdmin && (
                <Table.Td>
                  <Select
                    size="xs"
                    data={tiers.filter((t) => t.id !== tier.id).map((t) => ({ value: String(t.id), label: t.name }))}
                    placeholder="Move..."
                    value={null}
                    onChange={(value) => value && moveTable.mutate({ id: table.id, tierId: Number(value) })}
                    maw={160}
                  />
                </Table.Td>
                )}
                {isAdmin && (
                <Table.Td>
                  <Button size="xs" variant="light" onClick={() => { setEditingTable(table); openEdit(); }}>
                    Edit
                  </Button>
                </Table.Td>
                )}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
      {pageCount > 1 && (
        <Group justify="center" mt="md">
          <Pagination total={pageCount} value={currentPage} onChange={setPage} />
        </Group>
      )}
      <EditTableModal table={editingTable} tiers={tiers} opened={editOpened} onClose={closeEdit} />
    </>
  );
}

export default function CategorizeTables() {
  usePageTitle('Categorize Tables');
  const { data: tiers, isLoading: tiersLoading } = useTiers();
  const { data: tables, isLoading: tablesLoading } = useTrackedTables();
  const [activeTierId, setActiveTierId] = useState(null);
  const [search, setSearch] = useState('');
  const queryClient = useQueryClient();
  const { isAdmin, loading: authLoading } = useAuth();

  const sync = useMutation({
    mutationFn: () => client.post('tracked-tables/sync_from_baseline/', {}),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['tracked-tables'] }),
  });

  // Discovering new tables changes settings, so only admins trigger it.
  useEffect(() => {
    if (isAdmin) sync.mutate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isAdmin, authLoading]);

  useEffect(() => {
    if (tiers && tiers.length > 0 && activeTierId === null) {
      setActiveTierId(tiers[0].id);
    }
  }, [tiers, activeTierId]);

  if (tiersLoading || tablesLoading) {
    return <TableSkeleton />;
  }

  const activeTier = (tiers ?? []).find((t) => t.id === activeTierId) ?? tiers?.[0];
  const tierTableCounts = {};
  for (const table of tables ?? []) {
    tierTableCounts[table.tier] = (tierTableCounts[table.tier] ?? 0) + 1;
  }
  const activeTierTables = (tables ?? []).filter((t) => t.tier === activeTier?.id);

  return (
    <>
      <Group justify="space-between" mb="md">
        <Title order={3}>Categorize Tables</Title>
        {sync.isPending && <Text c="dimmed" size="sm">Discovering tables from baseline...</Text>}
      </Group>
      <TierTabs
        tiers={tiers}
        activeTierId={activeTier?.id}
        onChange={(id) => { setActiveTierId(id); setSearch(''); }}
        rightSection={isAdmin ? <TierManagePopover tiers={tiers} tierTableCounts={tierTableCounts} /> : null}
        searchSection={activeTierTables.length > 10 && (
          <TextInput
            placeholder="Filter by table name"
            value={search}
            onChange={(e) => setSearch(e.currentTarget.value)}
            w={280}
          />
        )}
      />
      {activeTier && (
        <TierPanel
          key={activeTier.id}
          tier={activeTier}
          tiers={tiers}
          tables={activeTierTables}
          search={search}
        />
      )}
    </>
  );
}
