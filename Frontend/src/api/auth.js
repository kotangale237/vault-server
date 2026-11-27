import { useQuery } from '@tanstack/react-query';

import client from './client';
import { queryClient } from './queryClient';

export async function login(username, password) {
  const { data } = await client.post('auth/login/', { username, password });
  localStorage.setItem('vault_token', data.token);
  // Drop anything cached while signed out (e.g. "not authenticated").
  queryClient.removeQueries({ queryKey: ['whoami'] });
  return data.token;
}

export function logout() {
  localStorage.removeItem('vault_token');
  queryClient.clear();
}

export function setToken(token) {
  localStorage.setItem('vault_token', token);
}

export const ROLE_LABELS = { admin: 'Admin', reviewer: 'Reviewer', auditor: 'Auditor' };

// Who is signed in and what their role allows. The server enforces all of
// this independently; these flags only decide which buttons to show.
export function useAuth() {
  const { data, isLoading } = useQuery({
    queryKey: ['whoami'],
    queryFn: () => client.get('auth/whoami/').then((res) => res.data).catch(() => ({ authenticated: false })),
    retry: false,
  });
  const role = data?.role ?? null;
  return {
    loading: isLoading,
    authenticated: data?.authenticated ?? false,
    username: data?.username ?? null,
    fullName: data?.full_name || data?.username || null,
    role,
    // A temporary password: the server refuses everything until the person chooses their own.
    mustChangePassword: Boolean(data?.must_change_password),
    initialSetup: Boolean(data?.initial_setup),
    isAdmin: role === 'admin',
    canVote: role === 'admin' || role === 'reviewer',
  };
}
