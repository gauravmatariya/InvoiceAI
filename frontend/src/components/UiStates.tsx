import React from 'react';
import { AlertCircle, RefreshCw, Inbox, AlertTriangle } from 'lucide-react';

export function LoadingPanel({ label = 'Loading workspace data...' }: { label?: string }) {
  return (
    <div
      className="card card-padded"
      role="status"
      aria-live="polite"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: '12px',
        padding: '28px 24px',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '10px',
          color: 'var(--ink-secondary)',
          fontWeight: 500,
        }}
      >
        <RefreshCw size={16} aria-hidden="true" className="spin" />
        <span>{label}</span>
      </div>
      <div
        style={{
          height: '12px',
          width: '62%',
          borderRadius: '6px',
          background: 'var(--bg-surface-hover)',
        }}
      />
      <div
        style={{
          height: '12px',
          width: '84%',
          borderRadius: '6px',
          background: 'var(--bg-surface-hover)',
        }}
      />
      <div
        style={{
          height: '12px',
          width: '44%',
          borderRadius: '6px',
          background: 'var(--bg-surface-hover)',
        }}
      />
    </div>
  );
}

export function ErrorPanel({
  title = 'Unable to load data',
  message,
  onRetry,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      className="banner banner-critical"
      role="alert"
      style={{ alignItems: 'center', padding: '16px 18px' }}
    >
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: '10px' }}>
        <AlertCircle size={18} style={{ flexShrink: 0, marginTop: '2px' }} />
        <div>
          <div style={{ fontWeight: 600 }}>{title}</div>
          <div style={{ marginTop: '2px', opacity: 0.92 }}>{message}</div>
        </div>
      </div>
      {onRetry && (
        <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry}>
          <RefreshCw size={14} />
          Retry
        </button>
      )}
    </div>
  );
}

export function EmptyPanel({
  title,
  description,
  actions,
}: {
  title: string;
  description: string;
  actions?: React.ReactNode;
}) {
  return (
    <div
      className="card"
      style={{
        padding: '44px 24px',
        textAlign: 'center',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: '10px',
      }}
    >
      <div
        style={{
          width: '44px',
          height: '44px',
          borderRadius: '12px',
          background: 'var(--accent-indigo-soft)',
          color: 'var(--accent-indigo)',
          display: 'grid',
          placeItems: 'center',
        }}
      >
        <Inbox size={20} aria-hidden="true" />
      </div>
      <h2 style={{ fontSize: '16px', fontWeight: 600 }}>{title}</h2>
      <p style={{ color: 'var(--ink-secondary)', maxWidth: '480px', fontSize: '13.5px' }}>
        {description}
      </p>
      {actions && (
        <div
          style={{
            marginTop: '8px',
            display: 'flex',
            flexWrap: 'wrap',
            gap: '10px',
            justifyContent: 'center',
          }}
        >
          {actions}
        </div>
      )}
    </div>
  );
}

export function StaleConflictBanner({
  message,
  onReload,
}: {
  message?: string;
  onReload: () => void;
}) {
  return (
    <div
      className="banner banner-critical"
      role="alert"
      style={{ marginBottom: '16px', alignItems: 'center' }}
    >
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: '10px' }}>
        <AlertTriangle size={18} style={{ flexShrink: 0, marginTop: '2px' }} />
        <div>
          <div style={{ fontWeight: 700 }}>409 Stale Conflict — Case Modified Elsewhere</div>
          <div style={{ marginTop: '2px' }}>
            {message ||
              'Another reviewer or match run updated this case since you opened it. Reload the latest version before applying your decision.'}
          </div>
        </div>
      </div>
      <button type="button" className="btn btn-danger btn-sm" onClick={onReload}>
        <RefreshCw size={14} />
        Reload latest
      </button>
    </div>
  );
}
