import {
  Alert, Badge, Button, Group, Modal, PasswordInput, Select, Switch, Table, Text, TextInput, Title,
} from '@mantine/core';
import { useForm } from '@mantine/form';
import { useDisclosure } from '@mantine/hooks';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { ROLE_LABELS, useAuth } from '../api/auth';
import client from '../api/client';
import { errorMessage } from '../api/errors';
import { formatDateTime } from '../ui/format';
import TableSkeleton from '../ui/TableSkeleton';
import usePageTitle from '../ui/usePageTitle';

const ROLE_OPTIONS = [
  { value: 'admin', label: 'Admin -- full access' },
  { value: 'reviewer', label: 'Reviewer -- decides on changes' },
  { value: 'auditor', label: 'Auditor -- read-only' },
];
const ROLE_COLORS = { admin: 'red', reviewer: 'blue', auditor: 'gray' };

const errorText = (error) => errorMessage(error);

function UserModal({ user, opened, onClose, isSelf }) {
  const queryClient = useQueryClient();
  const creating = !user;
  const form = useForm({
    initialValues: {
      username: user?.username ?? '',
      full_name: user?.full_name ?? '',
      role: user?.role ?? 'reviewer',
      is_active: user?.is_active ?? true,
      password: '',
    },
  });

  const save = useMutation({
    mutationFn: (values) => {
      const body = { full_name: values.full_name, role: values.role };
      if (values.password) body.password = values.password;
      if (creating) return client.post('users/', { ...body, username: values.username });
      const changes = { ...body, is_active: values.is_active };
      if (values.username.trim() !== user.username) changes.username = values.username.trim();
      return client.patch(`users/${user.id}/`, changes);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['users'] });
      onClose();
    },
  });

  return (
    <Modal opened={opened} onClose={onClose} title={creating ? 'Add user' : `Edit ${user.username}`}>
      <form onSubmit={form.onSubmit((values) => save.mutate(values))}>
        <TextInput
          label="Username" mb="sm" required
          description={creating ? 'What they type to sign in. Letters, digits and . @ + - _ only.'
            : (isSelf ? 'Changing your own username signs you out; sign in again with the new one.'
              : 'Changing this signs them out; they sign in again with the new username.')}
          {...form.getInputProps('username')}
        />
        <TextInput label="Full name" mb="sm" required {...form.getInputProps('full_name')} />
        <Select
          label="Role"
          mb="sm"
          data={ROLE_OPTIONS}
          allowDeselect={false}
          disabled={isSelf}
          description={isSelf ? 'You cannot change your own role.' : undefined}
          {...form.getInputProps('role')}
        />
        <PasswordInput
          label={creating ? 'Temporary password' : 'Reset password'}
          description={creating
            ? 'They will be asked to choose their own the first time they sign in.'
            : (isSelf ? 'Leave blank to keep your current password.'
              : 'Leave blank to keep the current password. A new one is temporary: they are signed out and must choose their own.')}
          mb="sm"
          required={creating}
          autoComplete="new-password"
          {...form.getInputProps('password')}
        />
        {!creating && (
          <Switch
            label="Account active"
            description={isSelf ? 'You cannot deactivate yourself.' : 'Inactive accounts cannot sign in.'}
            mb="md"
            disabled={isSelf}
            checked={form.values.is_active}
            onChange={(e) => form.setFieldValue('is_active', e.currentTarget.checked)}
          />
        )}
        {save.isError && <Text c="red" size="sm" mb="sm">{errorText(save.error)}</Text>}
        <Button type="submit" fullWidth loading={save.isPending}>{creating ? 'Create user' : 'Save'}</Button>
      </form>
    </Modal>
  );
}

export default function Users() {
  usePageTitle('Users');
  const { username: me, isAdmin } = useAuth();
  const [editing, setEditing] = useState(null);
  const [opened, { open, close }] = useDisclosure(false);

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['users'],
    queryFn: () => client.get('users/').then((res) => res.data),
    enabled: isAdmin,
  });

  const openFor = (user) => {
    setEditing(user);
    open();
  };

  if (!isAdmin) return <Text c="dimmed">Only admins can manage users.</Text>;

  return (
    <>
      <Group justify="space-between" mb="md">
        <Title order={3}>Users</Title>
        <Button onClick={() => openFor(null)}>Add user</Button>
      </Group>
      <Alert color="blue" mb="md">
        Changes are approved by two different people, so keep at least two active Reviewers or Admins. Accounts are
        deactivated rather than deleted, so past decisions always show who made them.
      </Alert>
      {isError && <Text c="red">{errorMessage(error, 'Could not load users.')}</Text>}
      {isLoading ? (
        <TableSkeleton rows={4} />
      ) : (
        <Table striped withTableBorder>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Name</Table.Th>
              <Table.Th>Username</Table.Th>
              <Table.Th>Role</Table.Th>
              <Table.Th>Status</Table.Th>
              <Table.Th>Last sign-in</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {(data ?? []).map((user) => (
              <Table.Tr key={user.id}>
                <Table.Td>{user.full_name || <Text c="dimmed" size="sm">(no name)</Text>}</Table.Td>
                <Table.Td>{user.username}{user.username === me && <Badge ml="xs" size="xs" variant="light">you</Badge>}</Table.Td>
                <Table.Td>
                  {user.role
                    ? <Badge color={ROLE_COLORS[user.role]}>{ROLE_LABELS[user.role]}</Badge>
                    : <Badge color="orange" variant="light">No access</Badge>}
                </Table.Td>
                <Table.Td>
                  {user.is_active ? 'Active' : <Text c="dimmed" size="sm">Inactive</Text>}
                  {user.must_change_password && <Badge ml="xs" size="xs" color="orange" variant="light">Temporary password</Badge>}
                </Table.Td>
                <Table.Td>{user.last_login ? formatDateTime(user.last_login) : 'Never'}</Table.Td>
                <Table.Td><Button size="xs" variant="light" onClick={() => openFor(user)}>Edit</Button></Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
      {/* key remounts the form so it never shows the previous person's values */}
      <UserModal
        key={editing?.id ?? 'new'}
        user={editing}
        opened={opened}
        onClose={close}
        isSelf={editing?.username === me}
      />
    </>
  );
}
