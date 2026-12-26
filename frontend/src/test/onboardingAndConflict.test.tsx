import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '../context/AuthContext';
import { storePrivateAuth, clearAllStoredSessions } from '../lib/api';
import { LandingPage } from '../pages/LandingPage';
import { ReconciliationsPage } from '../pages/ReconciliationsPage';
import { AppShell } from '../components/AppShell';
import { StaleConflictBanner } from '../components/UiStates';

function renderWithProviders(ui: React.ReactElement) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <AuthProvider>{ui}</AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('Onboarding & Navigation boundaries', () => {
  it('renders exact opening copy and CTAs on LandingPage', () => {
    renderWithProviders(<LandingPage />);

    expect(
      screen.getByRole('heading', { name: 'Catch invoice errors before payment.' }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Match supplier invoices against purchase orders and goods receipts/i),
    ).toBeInTheDocument();
    expect(
      screen.getAllByRole('button', { name: /Start reconciliation/i }).length,
    ).toBeGreaterThanOrEqual(1);
    expect(
      screen.getByRole('button', { name: /Explore a sample batch/i }),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/₹0\.01/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/₹0\.02/).length).toBeGreaterThanOrEqual(1);
  });

  it('renders only working workspace routes in AppShell sidebar', () => {
    renderWithProviders(
      <AppShell>
        <div>Desk content</div>
      </AppShell>,
    );

    const nav = screen.getByRole('navigation', { name: 'Primary navigation' });
    const links = Array.from(nav.querySelectorAll('a')).map((a) => ({
      text: a.textContent?.trim(),
      href: a.getAttribute('href'),
    }));

    expect(links).toEqual([
      { text: 'Overview', href: '/overview' },
      { text: 'Reconciliations', href: '/reconciliations' },
      { text: 'Exceptions', href: '/exceptions' },
      { text: 'Suppliers', href: '/suppliers' },
      { text: 'Reports', href: '/reports' },
      { text: 'Settings', href: '/settings' },
    ]);
  });

  it('renders 409 Stale Conflict recovery banner and triggers reload callback', () => {
    const onReload = vi.fn();
    render(
      <StaleConflictBanner
        message="Case version mismatch (expected 1, current 2)."
        onReload={onReload}
      />,
    );

    expect(screen.getByText(/409 Stale Conflict/i)).toBeInTheDocument();
    expect(screen.getByText(/Case version mismatch/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Reload latest/i }));
    expect(onReload).toHaveBeenCalledTimes(1);
  });

  it('transitions ReconciliationsPage cleanly from loading/anonymous to authenticated without hook mismatch', async () => {
    clearAllStoredSessions();
    storePrivateAuth('test-jwt-token', 'org-1');

    const origFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/auth/me')) {
        return new Response(
          JSON.stringify({
            access_token: 'test-jwt-token',
            user: { id: 'u1', email: 'qa@example.in', full_name: 'QA User' },
            organizations: [
              {
                id: 'org-1',
                name: 'QA Corp',
                slug: 'qa-corp',
                base_currency: 'INR',
                timezone: 'Asia/Kolkata',
                retention_days: 30,
                is_sample: false,
                role: 'ADMIN',
              },
            ],
            active_organization_id: 'org-1',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.endsWith('/api/batches')) {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response('{}', { status: 404, headers: { 'Content-Type': 'application/json' } });
    }) as typeof fetch;

    try {
      renderWithProviders(<ReconciliationsPage />);
      await waitFor(() => {
        expect(
          screen.getByRole('heading', { name: /Reconciliations & Upload Workbench/i }),
        ).toBeInTheDocument();
      });
    } finally {
      globalThis.fetch = origFetch;
      clearAllStoredSessions();
    }
  });
});
