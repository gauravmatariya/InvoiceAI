import React, { useEffect, useState } from 'react';
import { NavLink, Link, useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  Building2,
  FilePlus2,
  FileSpreadsheet,
  LayoutDashboard,
  LogIn,
  LogOut,
  Menu,
  Plus,
  RotateCcw,
  Settings,
  WifiOff,
  X,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { BrandMark } from './BrandMark';

interface NavItem {
  to: string;
  label: string;
  icon: React.ComponentType<{ size?: number; 'aria-hidden'?: boolean }>;
}

const NAV_ITEMS: NavItem[] = [
  { to: '/overview', label: 'Overview', icon: LayoutDashboard },
  { to: '/reconciliations', label: 'Reconciliations', icon: FilePlus2 },
  { to: '/exceptions', label: 'Exceptions', icon: AlertTriangle },
  { to: '/suppliers', label: 'Suppliers', icon: Building2 },
  { to: '/reports', label: 'Reports', icon: FileSpreadsheet },
  { to: '/settings', label: 'Settings', icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const {
    mode,
    isOnline,
    sessionExpiredMessage,
    clearSessionExpiredMessage,
    user,
    organizations,
    activeOrganization,
    openAuthModal,
    logout,
    switchOrganization,
    createWorkspace,
    resetSampleMode,
    enterSampleMode,
  } = useAuth();
  const navigate = useNavigate();

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [resettingSample, setResettingSample] = useState(false);
  const [newWorkspaceOpen, setNewWorkspaceOpen] = useState(false);
  const [newWorkspaceName, setNewWorkspaceName] = useState('');
  const [creatingWorkspace, setCreatingWorkspace] = useState(false);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && mobileMenuOpen) {
        setMobileMenuOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [mobileMenuOpen]);

  const handleResetSample = async () => {
    setResettingSample(true);
    try {
      await resetSampleMode();
    } finally {
      setResettingSample(false);
    }
  };

  const handleCreateWorkspace = async (e: React.FormEvent) => {
    e.preventDefault();
    if (newWorkspaceName.trim().length < 2) return;
    setCreatingWorkspace(true);
    try {
      await createWorkspace({ name: newWorkspaceName.trim(), base_currency: 'INR' });
      setNewWorkspaceName('');
      setNewWorkspaceOpen(false);
    } finally {
      setCreatingWorkspace(false);
    }
  };

  const navLinksContent = (
    <nav className="sidebar-nav" aria-label="Primary navigation">
      {NAV_ITEMS.map((item) => {
        const Icon = item.icon;
        return (
          <NavLink
            key={item.to}
            to={item.to}
            onClick={() => setMobileMenuOpen(false)}
            className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}
          >
            <Icon size={17} aria-hidden />
            <span>{item.label}</span>
          </NavLink>
        );
      })}
    </nav>
  );

  return (
    <div className="app-layout">
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>

      {/* Desktop 232px Sidebar */}
      <aside className="sidebar no-print" aria-label="Sidebar">
        <Link
          to="/"
          style={{
            padding: '4px 8px',
            display: 'inline-flex',
            alignItems: 'center',
            borderRadius: 'var(--radius-sm)',
          }}
        >
          <BrandMark />
        </Link>

        {navLinksContent}

        <div
          style={{
            padding: '12px 10px 4px',
            borderTop: '1px solid var(--border-slate)',
            fontSize: '12px',
            color: 'var(--ink-secondary)',
          }}
        >
          <div style={{ fontWeight: 600, color: 'var(--ink-primary)' }}>
            {activeOrganization ? activeOrganization.name : 'No active workspace'}
          </div>
          <div style={{ marginTop: '2px' }}>
            {mode === 'sample'
              ? 'Isolated Sample Session'
              : mode === 'authenticated'
                ? `${user?.full_name || user?.email} · ${activeOrganization?.role || 'MEMBER'}`
                : 'Sign in or explore sample'}
          </div>
        </div>
      </aside>

      {/* Mobile Drawer */}
      {mobileMenuOpen && (
        <div
          className="modal-backdrop no-print"
          style={{ justifyContent: 'flex-start', padding: 0 }}
          onClick={(e) => {
            if (e.target === e.currentTarget) setMobileMenuOpen(false);
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Mobile navigation"
            style={{
              width: '272px',
              maxWidth: '85vw',
              height: '100vh',
              background: 'var(--bg-surface)',
              borderRight: '1px solid var(--border-slate)',
              padding: '16px 14px',
              display: 'flex',
              flexDirection: 'column',
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                marginBottom: '8px',
              }}
            >
              <Link to="/" onClick={() => setMobileMenuOpen(false)}>
                <BrandMark />
              </Link>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                aria-label="Close navigation menu"
                onClick={() => setMobileMenuOpen(false)}
              >
                <X size={18} />
              </button>
            </div>
            {navLinksContent}
          </div>
        </div>
      )}

      <div className="main-column">
        <header className="topbar no-print">
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', minWidth: 0 }}>
            <button
              type="button"
              className="btn btn-secondary btn-sm mobile-only"
              aria-label="Open navigation menu"
              onClick={() => setMobileMenuOpen(true)}
            >
              <Menu size={18} />
            </button>

            <Link to="/" className="mobile-only" style={{ alignItems: 'center' }}>
              <BrandMark compact size={26} />
            </Link>

            {mode === 'authenticated' && organizations.length > 0 && (
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                <label htmlFor="workspace-switcher" className="sr-only">
                  Switch workspace
                </label>
                <select
                  id="workspace-switcher"
                  className="select"
                  style={{ width: 'auto', minWidth: '170px', maxWidth: '250px', minHeight: '34px' }}
                  value={activeOrganization?.id ?? ''}
                  onChange={(e) => switchOrganization(e.target.value)}
                >
                  {organizations.map((org) => (
                    <option key={org.id} value={org.id}>
                      {org.name} ({org.base_currency})
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  title="Create another workspace"
                  aria-label="Create another workspace"
                  onClick={() => setNewWorkspaceOpen((v) => !v)}
                >
                  <Plus size={15} />
                </button>
              </div>
            )}

            {mode === 'sample' && (
              <div
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '8px',
                  padding: '4px 10px',
                  borderRadius: 'var(--radius-pill)',
                  background: 'var(--status-warning-bg)',
                  border: '1px solid var(--status-warning-border)',
                  color: 'var(--status-warning)',
                  fontSize: '12px',
                  fontWeight: 600,
                }}
              >
                <span>Sample Mode (Isolated)</span>
                <button
                  type="button"
                  onClick={handleResetSample}
                  disabled={resettingSample}
                  style={{
                    border: 'none',
                    background: 'transparent',
                    color: 'inherit',
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '4px',
                    fontWeight: 700,
                    padding: '2px 4px',
                    textDecoration: 'underline',
                  }}
                >
                  <RotateCcw size={12} />
                  {resettingSample ? 'Resetting...' : 'Reset Sample'}
                </button>
              </div>
            )}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            {mode === 'anonymous' && (
              <>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={async () => {
                    await enterSampleMode();
                    navigate('/overview');
                  }}
                >
                  Explore sample
                </button>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => openAuthModal('signin')}
                >
                  <LogIn size={14} />
                  Sign in
                </button>
              </>
            )}

            {mode === 'sample' && (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => openAuthModal('register')}
              >
                <LogIn size={14} />
                Create Private Workspace
              </button>
            )}

            {mode === 'authenticated' && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={async () => {
                  await logout();
                  navigate('/');
                }}
              >
                <LogOut size={14} />
                Sign out
              </button>
            )}
          </div>
        </header>

        {newWorkspaceOpen && mode === 'authenticated' && (
          <div
            className="no-print"
            style={{
              background: 'var(--bg-surface-muted)',
              borderBottom: '1px solid var(--border-slate)',
              padding: '10px 28px',
            }}
          >
            <form
              onSubmit={handleCreateWorkspace}
              style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}
            >
              <label htmlFor="new-ws-name" className="field-label">
                New Workspace Name:
              </label>
              <input
                id="new-ws-name"
                className="input"
                style={{ maxWidth: '280px', minHeight: '34px' }}
                value={newWorkspaceName}
                onChange={(e) => setNewWorkspaceName(e.target.value)}
                placeholder="e.g., Pune Plant AP"
                required
                minLength={2}
              />
              <button
                type="submit"
                className="btn btn-primary btn-sm"
                disabled={creatingWorkspace}
              >
                {creatingWorkspace ? 'Creating...' : 'Create'}
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setNewWorkspaceOpen(false)}
              >
                Cancel
              </button>
            </form>
          </div>
        )}

        {!isOnline && (
          <div
            className="banner banner-warning no-print"
            role="status"
            style={{ margin: '12px 24px 0', alignItems: 'center' }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <WifiOff size={16} />
              <span>
                You appear to be offline. Cached views remain readable; uploads and case
                decisions require a connection.
              </span>
            </div>
          </div>
        )}

        {sessionExpiredMessage && (
          <div
            className="banner banner-warning no-print"
            role="alert"
            style={{ margin: '12px 24px 0', alignItems: 'center' }}
          >
            <span>{sessionExpiredMessage}</span>
            <div style={{ display: 'flex', gap: '8px' }}>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => {
                  clearSessionExpiredMessage();
                  openAuthModal('signin');
                }}
              >
                Sign in
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={clearSessionExpiredMessage}
              >
                Dismiss
              </button>
            </div>
          </div>
        )}

        <main id="main-content" className="content-area">
          {children}
        </main>
      </div>
    </div>
  );
}
