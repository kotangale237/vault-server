import { Navigate, Route, Routes } from 'react-router-dom';

import { useAuth } from './api/auth';
import Layout from './components/Layout';
import AuditLog from './pages/AuditLog';
import CategorizeTables from './pages/CategorizeTables';
import Integrity from './pages/Integrity';
import Login from './pages/Login';
import ReviewChanges from './pages/ReviewChanges';
import Uploads from './pages/Uploads';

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
        <Route path="/categorize-tables" element={<CategorizeTables />} />
        <Route path="/uploads" element={<Uploads />} />
        <Route path="/review-changes" element={<ReviewChanges />} />
        <Route path="/integrity" element={<Integrity />} />
        <Route path="/audit-log" element={<AuditLog />} />
        <Route path="*" element={<Navigate to="/categorize-tables" replace />} />
      </Route>
    </Routes>
  );
}
