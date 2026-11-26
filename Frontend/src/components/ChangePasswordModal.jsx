import { Button, Modal, PasswordInput, Text } from '@mantine/core';
import { useForm } from '@mantine/form';
import { notifications } from '@mantine/notifications';
import { useMutation } from '@tanstack/react-query';

import { setToken } from '../api/auth';
import client from '../api/client';

export default function ChangePasswordModal({ opened, onClose }) {
  const form = useForm({
    initialValues: { old_password: '', new_password: '', confirm: '' },
    validate: {
      confirm: (value, values) => (value === values.new_password ? null : 'Passwords do not match'),
    },
  });

  const change = useMutation({
    mutationFn: ({ old_password, new_password }) => client.post('auth/change-password/', { old_password, new_password }),
    onSuccess: ({ data }) => {
      // Changing the password signs out every session, this one included, so keep using the new token.
      setToken(data.token);
      notifications.show({ title: 'Password changed', message: 'Your password was updated.', color: 'green' });
      form.reset();
      onClose();
    },
  });

  return (
    <Modal opened={opened} onClose={onClose} title="Change password" size="sm">
      <form onSubmit={form.onSubmit((values) => change.mutate(values))}>
        <PasswordInput label="Current password" mb="sm" required autoComplete="current-password" {...form.getInputProps('old_password')} />
        <PasswordInput label="New password" mb="sm" required autoComplete="new-password" {...form.getInputProps('new_password')} />
        <PasswordInput label="Confirm new password" mb="md" required autoComplete="new-password" {...form.getInputProps('confirm')} />
        {change.isError && (
          <Text c="red" size="sm" mb="sm">{change.error?.response?.data?.error ?? 'Could not change password.'}</Text>
        )}
        <Button type="submit" fullWidth loading={change.isPending}>Change password</Button>
      </form>
    </Modal>
  );
}
