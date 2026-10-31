import { ActionIcon, Box, Button, Divider, Group, Modal, Popover, Stack, Text, TextInput } from '@mantine/core';
import { useDisclosure } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { GearSix, PencilSimple, Plus, Trash } from '@phosphor-icons/react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import client from '../api/client';
import { tierColor } from './TierTabs';

function RenameTierModal({ tier, opened, onClose }) {
  const queryClient = useQueryClient();
  const [name, setName] = useState('');

  useEffect(() => {
    if (tier) setName(tier.name);
  }, [tier]);

  const rename = useMutation({
    mutationFn: () => client.patch(`tiers/${tier.id}/`, { name }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tiers'] });
      onClose();
    },
  });

  if (!tier) return null;

  return (
    <Modal opened={opened} onClose={onClose} title="Rename tier" size="sm">
      <TextInput
        value={name}
        onChange={(e) => setName(e.currentTarget.value)}
        data-autofocus
        mb="md"
        onKeyDown={(e) => e.key === 'Enter' && name.trim() && rename.mutate()}
      />
      {rename.isError && <Text c="red" size="sm" mb="sm">Could not rename. Try again.</Text>}
      <Button fullWidth loading={rename.isPending} disabled={!name.trim()} onClick={() => rename.mutate()}>
        Save
      </Button>
    </Modal>
  );
}

export default function TierManagePopover({ tiers, tierTableCounts = {} }) {
  const queryClient = useQueryClient();
  const [opened, { close, toggle }] = useDisclosure(false);
  const [newName, setNewName] = useState('');
  const [renamingTier, setRenamingTier] = useState(null);
  const [renameOpened, { open: openRename, close: closeRename }] = useDisclosure(false);

  const create = useMutation({
    mutationFn: () => client.post('tiers/', { name: newName }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tiers'] });
      setNewName('');
    },
  });

  const remove = useMutation({
    mutationFn: (tier) => client.delete(`tiers/${tier.id}/`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['tiers'] }),
    onError: (error) => notifications.show({
      title: 'Could not delete tier',
      message: error?.response?.data?.error ?? 'Try again.',
      color: 'red',
    }),
  });

  return (
    <>
      <Popover opened={opened} onChange={toggle} position="bottom-end" withArrow shadow="md" width={280}>
        <Popover.Target>
          <ActionIcon variant="light" onClick={toggle} aria-label="Manage tiers">
            <GearSix size={16} />
          </ActionIcon>
        </Popover.Target>
        <Popover.Dropdown>
          <Text size="xs" fw={700} c="dimmed" mb="xs">MANAGE TIERS</Text>
          <Stack gap={6} mb="sm">
            {tiers.map((tier) => {
              const tableCount = tierTableCounts[tier.id] ?? 0;
              return (
                <Group key={tier.id} justify="space-between" wrap="nowrap">
                  <Group gap={6} wrap="nowrap" style={{ minWidth: 0 }}>
                    <Box
                      w={8}
                      h={8}
                      style={{ borderRadius: '50%', backgroundColor: `var(--mantine-color-${tierColor(tier)}-6)`, flexShrink: 0 }}
                    />
                    <Text size="sm" truncate>{tier.name}</Text>
                  </Group>
                  <Group gap={2} wrap="nowrap">
                    <ActionIcon
                      size="sm"
                      variant="subtle"
                      color="gray"
                      onClick={() => { setRenamingTier(tier); openRename(); close(); }}
                      aria-label={`Rename ${tier.name}`}
                    >
                      <PencilSimple size={14} />
                    </ActionIcon>
                    <ActionIcon
                      size="sm"
                      variant="subtle"
                      color="red"
                      disabled={tableCount > 0}
                      loading={remove.isPending && remove.variables?.id === tier.id}
                      onClick={() => remove.mutate(tier)}
                      aria-label={`Delete ${tier.name}`}
                      title={tableCount > 0 ? 'Move every table out first' : 'Delete tier'}
                    >
                      <Trash size={14} />
                    </ActionIcon>
                  </Group>
                </Group>
              );
            })}
          </Stack>
          <Divider mb="sm" />
          <Group gap={6} wrap="nowrap">
            <TextInput
              size="xs"
              placeholder="New tier name"
              value={newName}
              onChange={(e) => setNewName(e.currentTarget.value)}
              onKeyDown={(e) => e.key === 'Enter' && newName.trim() && create.mutate()}
              style={{ flex: 1 }}
            />
            <ActionIcon
              size="lg"
              variant="filled"
              disabled={!newName.trim()}
              loading={create.isPending}
              onClick={() => create.mutate()}
              aria-label="Add tier"
            >
              <Plus size={14} />
            </ActionIcon>
          </Group>
        </Popover.Dropdown>
      </Popover>
      <RenameTierModal tier={renamingTier} opened={renameOpened} onClose={closeRename} />
    </>
  );
}
