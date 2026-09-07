import { Navigate, Route, Routes } from 'react-router-dom';

import { useAuth } from './api/auth';
import Layout from './components/Layout';
import AuditLog from './pages/AuditLog';
import DiffReview from './pages/DiffReview';
import Login from './pages/Login';
import SyncBatches from './pages/SyncBatches';
import TrackedTables from './pages/TrackedTables';

function RequireAuth({ children }) {
  const { loading, authenticated } = useAuth();
  if (loading) return null;
  if (!authenticated) return <Navigate to="/login" replace />;
  return children;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        element={(
          <RequireAuth>
            <Layout />
          </RequireAuth>
        )}
      >
        <Route path="/tracked-tables" element={<TrackedTables />} />
        <Route path="/sync-batches" element={<SyncBatches />} />
        <Route path="/diff-review" element={<DiffReview />} />
        <Route path="/audit-log" element={<AuditLog />} />
        <Route path="*" element={<Navigate to="/tracked-tables" replace />} />
      </Route>
    </Routes>
  );
}
