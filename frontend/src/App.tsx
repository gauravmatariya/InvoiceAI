import React from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AuthProvider } from './context/AuthContext';
import { AppShell } from './components/AppShell';
import { AuthModal } from './components/AuthModal';
import { LandingPage } from './pages/LandingPage';
import { OverviewPage } from './pages/OverviewPage';
import { ReconciliationsPage } from './pages/ReconciliationsPage';
import { ExceptionsPage } from './pages/ExceptionsPage';
import { CaseDetailPage } from './pages/CaseDetailPage';
import { SuppliersPage } from './pages/SuppliersPage';
import { ReportsPage } from './pages/ReportsPage';
import { SettingsPage } from './pages/SettingsPage';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 20_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

function ShellRoute({ children }: { children: React.ReactNode }) {
  return <AppShell>{children}</AppShell>;
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <Routes>
            <Route path="/" element={<LandingPage />} />
            <Route
              path="/overview"
              element={
                <ShellRoute>
                  <OverviewPage />
                </ShellRoute>
              }
            />
            <Route
              path="/reconciliations"
              element={
                <ShellRoute>
                  <ReconciliationsPage />
                </ShellRoute>
              }
            />
            <Route
              path="/reconciliations/new"
              element={
                <ShellRoute>
                  <ReconciliationsPage />
                </ShellRoute>
              }
            />
            <Route
              path="/exceptions"
              element={
                <ShellRoute>
                  <ExceptionsPage />
                </ShellRoute>
              }
            />
            <Route
              path="/exceptions/:caseId"
              element={
                <ShellRoute>
                  <CaseDetailPage />
                </ShellRoute>
              }
            />
            <Route
              path="/suppliers"
              element={
                <ShellRoute>
                  <SuppliersPage />
                </ShellRoute>
              }
            />
            <Route
              path="/reports"
              element={
                <ShellRoute>
                  <ReportsPage />
                </ShellRoute>
              }
            />
            <Route
              path="/settings"
              element={
                <ShellRoute>
                  <SettingsPage />
                </ShellRoute>
              }
            />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
          <AuthModal />
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  );
}

export default App;
