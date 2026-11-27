import axios from 'axios';

export const host = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000';

// Left in sessionStorage when the app ends a session, so the sign-in page can say why.
export const SIGNED_OUT_FLAG = 'vault_signed_out';

const client = axios.create({ baseURL: `${host}/api/` });

client.interceptors.request.use((config) => {
  const token = localStorage.getItem('vault_token');
  if (token) {
    config.headers.Authorization = `Token ${token}`;
  }
  return config;
});

client.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      // The server ended the session (it was idle too long, or the account was switched off).
      const hadSession = Boolean(localStorage.getItem('vault_token'));
      localStorage.removeItem('vault_token');
      if (hadSession) {
        try {
          sessionStorage.setItem(SIGNED_OUT_FLAG, '1');
        } catch {
          // Storage can be blocked; the message is a courtesy, signing in still works.
        }
      }
      if (window.location.pathname !== '/login') {
        window.location.href = '/login';
      }
    }
    return Promise.reject(error);
  },
);

export default client;
