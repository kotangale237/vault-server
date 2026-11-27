import { Group, Text, Title } from '@mantine/core';
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { useAuth } from '../api/auth';
import client from '../api/client';
import TableSkeleton from '../ui/TableSkeleton';
import usePageTitle from '../ui/usePageTitle';
import TierTabs from '../components/TierTabs';
import { TableDetailView, TableListView, useTableSummary } from './review/TableViews';

function useTiers() {
  return useQuery({ queryKey: ['tiers'], queryFn: () => client.get('tiers/').then((res) => res.data) });
}

export default function ReviewChanges() {
  usePageTitle('Review Changes');
  const { data: tiers, isLoading: tiersLoading } = useTiers();
  const { data: globalSummary } = useTableSummary(null);
  const { username: currentUsername } = useAuth();
  const [activeTierId, setActiveTierId] = useState(null);
  const [selectedTable, setSelectedTable] = useState(null);

  if (tiersLoading) return <TableSkeleton />;

  const activeTier = (tiers ?? []).find((t) => t.id === activeTierId) ?? tiers?.[0];

  if (selectedTable) {
    return (
      <TableDetailView
        tierName={activeTier.name}
        table={selectedTable}
        onBack={() => setSelectedTable(null)}
        currentUsername={currentUsername}
      />
    );
  }

  return (
    <>
      <Group mb="lg" align="baseline" gap="xs">
        <Title order={3}>Review Changes</Title>
        <Text c="dimmed" size="sm">
          {globalSummary ? `${globalSummary.length} tables have been modified across all tiers` : ' '}
        </Text>
      </Group>
      <TierTabs tiers={tiers} activeTierId={activeTier?.id} onChange={setActiveTierId} />
      {activeTier ? (
        <TableListView key={activeTier.id} tierName={activeTier.name} onSelectTable={setSelectedTable} />
      ) : (
        <Text c="dimmed">No tiers configured yet.</Text>
      )}
    </>
  );
}
