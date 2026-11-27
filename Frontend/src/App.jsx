import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';

import { useAuth } from './api/auth';
import Layout from './components/Layout';

// Each screen is loaded the first time it is opened, so the first page load
// downloads only what it needs instead of the whole app.
const Login = lazy(() => import('./pages/Login'));
const Dashboard = lazy(() => import('./pages/Dashboard'));
const CategorizeTables = lazy(() => import('./pages/CategorizeTables'));
const Uploads = lazy(() => import('./pages/Uploads'));
const ReviewChanges = lazy(() => import('./pages/ReviewChanges'));
const KnownDifferences = lazy(() => import('./pages/KnownDifferences'));
const Integrity = lazy(() => import('./pages/Integrity'));
const AuditLog = lazy(() => import('./pages/AuditLog'));
const Users = lazy(() => import('./pages/Users'));
const SetPassword = lazy(() => import('./pages/SetPassword'));

function RequireAuth({ children }) {
  const { loading, authenticated, mustChangePassword } = useAuth();
  if (loading) return null;
  if (!authenticated) return <Navigate to="/login" replace />;
  if (mustChangePassword) return <Navigate to="/set-password" replace />;
  return children;
}

// Pages only admins may open; anyone else is sent back to the dashboard (the server refuses them as well).
function AdminOnly({ children }) {
  const { isAdmin } = useAuth();
  return isAdmin ? children : <Navigate to="/dashboard" replace />;
}

export default function App() {
  return (
    <Suspense fallback={null}>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/set-password" element={<SetPassword />} />
        <Route
          element={(
            <RequireAuth>
              <Layout />
            </RequireAuth>
          )}
        >
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/categorize-tables" element={<CategorizeTables />} />
          <Route path="/uploads" element={<Uploads />} />
          <Route path="/review-changes" element={<ReviewChanges />} />
          <Route path="/known-differences" element={<KnownDifferences />} />
          <Route path="/integrity" element={<AdminOnly><Integrity /></AdminOnly>} />
          <Route path="/audit-log" element={<AuditLog />} />
          <Route path="/users" element={<Users />} />
          <Route path="*" element={<Navigate to="/dashboard" replace />} />
        </Route>
      </Routes>
    </Suspense>
  );
}
