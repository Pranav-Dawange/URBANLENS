/**
 * src/components/ProtectedRoute.tsx
 * ==================================
 * Guards all dashboard routes.
 * If session is loading → shows a minimal full-screen spinner.
 * If no session → redirects to /login.
 * If session exists → renders the child route via <Outlet />.
 */

import { Navigate, Outlet } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';

export default function ProtectedRoute() {
  const { session, loading } = useAuth();

  if (loading) {
    return (
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          height: '100vh',
          background: '#0b1622',
        }}
      >
        <div
          style={{
            width: 40,
            height: 40,
            border: '3px solid rgba(56,189,248,0.2)',
            borderTopColor: '#38bdf8',
            borderRadius: '50%',
            animation: 'spin 0.8s linear infinite',
          }}
        />
        <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
      </div>
    );
  }

  if (!session) {
    return <Navigate to="/login" replace />;
  }

  return <Outlet />;
}
