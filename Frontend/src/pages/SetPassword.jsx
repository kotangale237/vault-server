import { Alert, Anchor, Button, PasswordInput, Stack, Text, TextInput, Title } from '@mantine/core';
import { useForm } from '@mantine/form';
import { notifications } from '@mantine/notifications';
import { useMutation } from '@tanstack/react-query';
import { Navigate, useNavigate } from 'react-router-dom';

import { logout, setToken, useAuth } from '../api/auth';
import client from '../api/client';
import { errorMessage } from '../api/errors';
import { queryClient } from '../api/queryClient';
import AuthShell from '../components/AuthShell';
import usePageTitle from '../ui/usePageTitle';

// Shown after signing in with a temporary password (a new account, an admin's reset, or the
// starting admin of a fresh install). The server refuses everything else until this is done.
// The starting admin also chooses their own full name and username here.
export default function SetPassword() {
  usePageTitle('Choose your password');
  const { loading, authenticated, mustChangePassword, initialSetup, username } = useAuth();
  if (loading) return null;
  if (!authenticated) return <Navigate to="/login" replace />;
  if (!mustChangePassword) return <Navigate to="/dashboard" replace />;
  // Rendered only once the account is known, so the form starts with the real username filled in.
  return <SetPasswordForm initialSetup={initialSetup} startingUsername={username ?? ''} />;
}

function SetPasswordForm({ initialSetup, startingUsername }) {
  const navigate = useNavigate();

  const form = useForm({
    initialValues: { full_name: '', username: startingUsername, old_password: '', new_password: '', confirm: '' },
    validate: {
      confirm: (value, values) => (value === values.new_password ? null : 'The two passwords do not match'),
    },
  });

  const save = useMutation({
    mutationFn: (values) => {
      const body = { old_password: values.old_password, new_password: values.new_password };
      if (initialSetup) {
        body.full_name = values.full_name;
        body.username = values.username;
      }
      return client.post('auth/change-password/', body);
    },
    onSuccess: ({ data }) => {
      setToken(data.token); // changing the password ends every session, this one included
      queryClient.removeQueries({ queryKey: ['whoami'] });
      notifications.show({ title: 'All set', message: 'Your account is ready.', color: 'green' });
      navigate('/dashboard');
    },
  });

  const handleSignOut = () => {
    logout();
    navigate('/login');
  };

  return (
    <AuthShell
      lead={initialSetup ? 'Welcome to the Vault. Let us set up your account.' : 'One more step before you continue.'}
      footer="Your password is known only to you. Administrators can reset it, but cannot see it."
    >
      <Title order={3} mb="xs">{initialSetup ? 'Set up your account' : 'Choose your password'}</Title>
      <Text size="sm" c="dimmed" mb="md">
        {initialSetup
          ? 'Enter your name, choose your own username, and replace the starting password.'
          : 'You signed in with a temporary password. Choose your own to continue.'}
      </Text>
      <form onSubmit={form.onSubmit((values) => save.mutate(values))}>
        <Stack>
          {save.isError && <Alert color="red" role="alert">{errorMessage(save.error)}</Alert>}
          {initialSetup && (
            <>
              <TextInput label="Your full name" required autoFocus autoComplete="name" {...form.getInputProps('full_name')} />
              <TextInput
                label="Your username"
                description="What you will type to sign in. Letters, digits and . @ + - _ only."
                required autoComplete="username"
                {...form.getInputProps('username')}
              />
            </>
          )}
          <PasswordInput
            label={initialSetup ? 'Starting password' : 'Temporary password'}
            required autoFocus={!initialSetup} autoComplete="current-password"
            {...form.getInputProps('old_password')}
          />
          <PasswordInput
            label="New password"
            description="At least 8 characters, not a common password, and not similar to your username."
            required autoComplete="new-password"
            {...form.getInputProps('new_password')}
          />
          <PasswordInput label="Confirm new password" required autoComplete="new-password" {...form.getInputProps('confirm')} />
          <Button type="submit" loading={save.isPending}>{initialSetup ? 'Save and continue' : 'Set password'}</Button>
          <Text size="xs" c="dimmed" ta="center">
            Not you? <Anchor component="button" type="button" size="xs" onClick={handleSignOut}>Sign out</Anchor>
          </Text>
        </Stack>
      </form>
    </AuthShell>
  );
}
