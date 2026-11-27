import { useEffect } from 'react';

// Puts the page name in the browser tab (and gives screen readers a title for each screen).
export default function usePageTitle(title) {
  useEffect(() => {
    document.title = title ? `${title} - Vault Server` : 'Vault Server';
  }, [title]);
}
