import React, { useEffect, useRef, useState } from 'react';
import { ShieldCheck, X, AlertCircle } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { ApiError } from '../lib/api';

export function AuthModal() {
  const {
    authModalOpen,
    authModalInitialTab,
    closeAuthModal,
    login,
    register,
  } = useAuth();
  const navigate = useNavigate();

  const [tab, setTab] = useState<'signin' | 'register'>(authModalInitialTab);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [workspaceName, setWorkspaceName] = useState('');
  const [baseCurrency, setBaseCurrency] = useState('INR');
  const [roundingMode, setRoundingMode] = useState<'HALF_UP' | 'HALF_EVEN'>('HALF_UP');
  const [roundingTolerance, setRoundingTolerance] = useState('0.00');
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const firstInputRef = useRef<HTMLInputElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setTab(authModalInitialTab);
    setErrorMsg(null);
  }, [authModalInitialTab, authModalOpen]);

  useEffect(() => {
    if (!authModalOpen) return;
    const prevActive = document.activeElement as HTMLElement | null;
    window.setTimeout(() => {
      firstInputRef.current?.focus();
    }, 20);

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        closeAuthModal();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      prevActive?.focus?.();
    };
  }, [authModalOpen, closeAuthModal]);

  if (!authModalOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setSubmitting(true);
    try {
      if (tab === 'signin') {
        await login({ email: email.trim(), password });
      } else {
        await register({
          email: email.trim(),
          password,
          full_name: fullName.trim(),
          workspace_name: workspaceName.trim(),
          base_currency: baseCurrency,
          rounding_mode: roundingMode,
          amount_rounding_tolerance: roundingTolerance || '0.00',
        });
      }
      closeAuthModal();
      navigate('/overview');
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message);
      } else {
        setErrorMsg('Authentication failed. Please check your details and try again.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) closeAuthModal();
      }}
    >
      <div
        ref={panelRef}
        className="modal-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="auth-modal-title"
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'flex-start',
            justifyContent: 'space-between',
            gap: '12px',
            marginBottom: '16px',
          }}
        >
          <div>
            <h2
              id="auth-modal-title"
              style={{ fontSize: '18px', fontWeight: 700, color: 'var(--ink-primary)' }}
            >
              {tab === 'signin' ? 'Sign in to InvoiceAI' : 'Create Private Workspace'}
            </h2>
            <p style={{ marginTop: '4px', fontSize: '13px', color: 'var(--ink-secondary)' }}>
              {tab === 'signin'
                ? 'Access your isolated company workspace, batches, and audit logs.'
                : 'Set up an isolated tenant workspace with strict reconciliation policy defaults.'}
            </p>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-label="Close dialog"
            onClick={closeAuthModal}
          >
            <X size={18} />
          </button>
        </div>

        <div
          role="tablist"
          aria-label="Account mode"
          style={{
            display: 'grid',
            gridTemplateColumns: '1fr 1fr',
            gap: '6px',
            padding: '4px',
            background: 'var(--bg-surface-muted)',
            borderRadius: 'var(--radius-sm)',
            border: '1px solid var(--border-slate)',
            marginBottom: '18px',
          }}
        >
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'signin'}
            className={`btn btn-sm ${tab === 'signin' ? 'btn-primary' : 'btn-ghost'}`}
            onClick={() => {
              setTab('signin');
              setErrorMsg(null);
            }}
          >
            Sign in
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'register'}
            className={`btn btn-sm ${tab === 'register' ? 'btn-primary' : 'btn-ghost'}`}
            onClick={() => {
              setTab('register');
              setErrorMsg(null);
            }}
          >
            Create workspace
          </button>
        </div>

        {errorMsg && (
          <div
            className="banner banner-critical"
            role="alert"
            style={{ marginBottom: '14px' }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <AlertCircle size={16} />
              <span>{errorMsg}</span>
            </div>
          </div>
        )}

        <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
          {tab === 'register' && (
            <>
              <div className="field">
                <label className="field-label" htmlFor="auth-fullname">
                  Your full name
                </label>
                <input
                  id="auth-fullname"
                  ref={firstInputRef}
                  className="input"
                  type="text"
                  required
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Aarav Mehta"
                />
              </div>

              <div className="field">
                <label className="field-label" htmlFor="auth-workspace">
                  Company / Workspace name
                </label>
                <input
                  id="auth-workspace"
                  className="input"
                  type="text"
                  required
                  minLength={2}
                  value={workspaceName}
                  onChange={(e) => setWorkspaceName(e.target.value)}
                  placeholder="Mehta Industrial Distributors Pvt Ltd"
                />
              </div>
            </>
          )}

          <div className="field">
            <label className="field-label" htmlFor="auth-email">
              Work email
            </label>
            <input
              id="auth-email"
              ref={tab === 'signin' ? firstInputRef : undefined}
              className="input"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="ap-team@company.in"
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="auth-password">
              Password {tab === 'register' && '(minimum 8 characters)'}
            </label>
            <input
              id="auth-password"
              className="input"
              type="password"
              required
              minLength={tab === 'register' ? 8 : 1}
              autoComplete={tab === 'signin' ? 'current-password' : 'new-password'}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
            />
          </div>

          {tab === 'register' && (
            <div
              style={{
                padding: '12px',
                borderRadius: 'var(--radius-md)',
                background: 'var(--bg-surface-muted)',
                border: '1px solid var(--border-slate)',
                display: 'flex',
                flexDirection: 'column',
                gap: '10px',
              }}
            >
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '6px',
                  fontSize: '12.5px',
                  fontWeight: 600,
                }}
              >
                <ShieldCheck size={15} color="var(--accent-indigo)" />
                <span>Initial Strict Tolerance & Rounding Policy</span>
              </div>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
                  gap: '8px',
                }}
              >
                <div className="field">
                  <label className="field-label" htmlFor="auth-currency">
                    Currency
                  </label>
                  <select
                    id="auth-currency"
                    className="select"
                    value={baseCurrency}
                    onChange={(e) => setBaseCurrency(e.target.value)}
                  >
                    <option value="INR">INR (₹)</option>
                    <option value="USD">USD ($)</option>
                  </select>
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="auth-rounding-mode">
                    Rounding
                  </label>
                  <select
                    id="auth-rounding-mode"
                    className="select"
                    value={roundingMode}
                    onChange={(e) =>
                      setRoundingMode(e.target.value as 'HALF_UP' | 'HALF_EVEN')
                    }
                  >
                    <option value="HALF_UP">HALF_UP</option>
                    <option value="HALF_EVEN">HALF_EVEN</option>
                  </select>
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="auth-tolerance">
                    Rounding tol. (₹)
                  </label>
                  <input
                    id="auth-tolerance"
                    className="input tabular-nums"
                    type="number"
                    step="0.01"
                    min="0"
                    value={roundingTolerance}
                    onChange={(e) => setRoundingTolerance(e.target.value)}
                  />
                </div>
              </div>
              <p className="field-hint">
                Strict default <strong>₹0.00</strong> flags every paise mismatch. Setting{' '}
                <span className="tabular-nums">₹0.01</span> allows a ₹0.01 tax rounding delta while
                still flagging <span className="tabular-nums">₹0.02</span> for review.
              </p>
            </div>
          )}

          <div
            style={{
              display: 'flex',
              justifyContent: 'flex-end',
              gap: '10px',
              marginTop: '4px',
            }}
          >
            <button type="button" className="btn btn-secondary" onClick={closeAuthModal}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting
                ? 'Submitting...'
                : tab === 'signin'
                  ? 'Sign in'
                  : 'Create workspace & continue'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
