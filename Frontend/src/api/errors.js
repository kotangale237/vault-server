// One place that turns a failed request into a sentence a person can act on,
// so every screen explains problems the same way (and a connection problem is
// never mistaken for a wrong password or "try again").

export function errorMessage(error, fallback = 'Something went wrong. Please try again.') {
  if (!error) return fallback;

  if (!error.response) {
    return error.code === 'ECONNABORTED'
      ? 'The server took too long to answer. Please try again.'
      : "Can't reach the Vault server. Check that it is running, then try again.";
  }

  const { status, data } = error.response;
  if (data && typeof data === 'object') {
    if (typeof data.error === 'string') return data.error;
    if (typeof data.detail === 'string') return data.detail;
    // DRF field errors: { field: ["message", ...] }
    const parts = Object.values(data).flat().filter((part) => typeof part === 'string');
    if (parts.length > 0) return parts.join(' ');
  }
  if (status === 401) return 'Your session has ended. Please sign in again.';
  if (status === 403) return 'Your role does not allow this.';
  if (status === 404) return 'That item no longer exists.';
  if (status === 409) return 'That conflicts with something that just changed. Refresh and try again.';
  if (status >= 500) return 'The server hit an error. Try again, and tell an admin if it keeps happening.';
  return fallback;
}
