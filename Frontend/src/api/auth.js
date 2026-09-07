import { useEffect, useState } from 'react';

import client from './client';

export async function login(username, password) {
  const { data } = await client.post('auth/login/', { username, password });
  localStorage.setItem('vault_token', data.token);
  return data.token;
}

export function logout() {
  localStorage.removeItem('vault_token');
}

export function useAuth() {
  const [status, setStatus] = useState({ loading: true, authenticated: false, username: null });

  useEffect(() => {
    let cancelled = false;
    client.get('auth/whoami/').then(({ data }) => {
      if (!cancelled) {
        setStatus({ loading: false, authenticated: data.authenticated, username: data.username ?? null });
      }
    }).catch(() => {
      if (!cancelled) {
        setStatus({ loading: false, authenticated: false, username: null });
      }
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return status;
}
