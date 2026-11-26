import { QueryClient } from '@tanstack/react-query';

// One shared instance so sign-in / sign-out (api/auth.js) can reset cached
// data -- otherwise the next person to sign in could briefly see the previous
// person's role and screens.
export const queryClient = new QueryClient();
