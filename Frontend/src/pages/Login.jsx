import { Alert, Button, PasswordInput, Stack, Text, TextInput, Title } from '@mantine/core';
import { useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';

import { login, useAuth } from '../api/auth';
import { SIGNED_OUT_FLAG, host } from '../api/client';
import { errorMessage } from '../api/errors';
import AuthShell from '../components/AuthShell';
import usePageTitle from '../ui/usePageTitle';

// Say what actually went wrong. A wrong password, a server that is down and a
// page pointed at the wrong server all need different fixes, and showing
// "invalid password" for all of them sends people the wrong way.
function loginProblem(err) {
  if (!err.response) {
    return { title: "Can't reach the Vault server", text: `Nothing answered at ${host}. Check that the Vault server is running and that this address is right.` };
  }
  if (err.response.status === 404) {
    return {
      title: "This isn't the Vault server",
      text: `The sign-in page was not found at ${host}. Another application may be running at that address. Check VITE_API_BASE_URL in Frontend/.env.local.`,
    };
  }
  if (err.response.status === 400 && err.response.data?.non_field_errors) {
    return { title: 'Wrong username or password', text: 'Check both and try again. Passwords are case-sensitive.' };
  }
  return { title: 'Could not sign in', text: errorMessage(err) };
}

// The app leaves a note here when it ends a session (see api/client.js), so the
// person is told why they are back at the sign-in page. Read once, then cleared.
function wasSignedOut() {
  try {
    const flagged = sessionStorage.getItem(SIGNED_OUT_FLAG) === '1';
    sessionStorage.removeItem(SIGNED_OUT_FLAG);
    return flagged;
  } catch {
    return false;
  }
}

export default function Login() {
  usePageTitle('Sign in');
  const { loading, authenticated } = useAuth();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [problem, setProblem] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [signedOut] = useState(wasSignedOut);
  const navigate = useNavigate();

  // Already signed in (an old bookmark, say): there is nothing to sign in to.
  if (!loading && authenticated) return <Navigate to="/dashboard" replace />;
  if (loading) return null;

  const handleSubmit = async (event) => {
    event.preventDefault();
    setProblem(null);
    setSubmitting(true);
    try {
      await login(username.trim(), password);
      navigate('/dashboard');
    } catch (err) {
      setProblem(loginProblem(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthShell
      lead="Independent verification of Fusion's critical records"
      footer="Authorised use only. Activity on this system is recorded in an audit log."
    >
      <Title order={3} mb="md">Sign in</Title>
      <form onSubmit={handleSubmit}>
        <Stack>
          {signedOut && !problem && (
            <Alert color="blue" title="You were signed out" role="status">
              Your session ended. Please sign in again.
            </Alert>
          )}
          {problem && <Alert color="red" title={problem.title} role="alert">{problem.text}</Alert>}
          <TextInput
            label="Username" value={username} onChange={(e) => setUsername(e.currentTarget.value)}
            autoComplete="username" required autoFocus
          />
          <PasswordInput
            label="Password" value={password} onChange={(e) => setPassword(e.currentTarget.value)}
            autoComplete="current-password" required
          />
          <Button type="submit" loading={submitting}>Sign in</Button>
          <Text size="xs" c="dimmed" ta="center">Forgot your password? Ask an administrator to reset it.</Text>
        </Stack>
      </form>
    </AuthShell>
  );
}
