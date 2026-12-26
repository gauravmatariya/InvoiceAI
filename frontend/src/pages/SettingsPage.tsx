import React, { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  Lock,
  Scale,
  ShieldAlert,
  Trash2,
  UserPlus,
  Users,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api, ApiError } from '../lib/api';
import { formatIstDateTime } from '../lib/format';
import { EmptyPanel, ErrorPanel, LoadingPanel } from '../components/UiStates';

export function SettingsPage() {
  const { mode, activeOrganization, openAuthModal, enterSampleMode } = useAuth();
  const queryClient = useQueryClient();

  const settingsQuery = useQuery({
    queryKey: ['settings', mode, activeOrganization?.id],
    queryFn: () => api.getSettings(),
    enabled: mode !== 'anonymous',
  });

  const batchesQuery = useQuery({
    queryKey: ['batches', mode, activeOrganization?.id],
    queryFn: () => api.listBatches(),
    enabled: mode !== 'anonymous',
  });

  // Policy State
  const [policyName, setPolicyName] = useState('');
  const [qtyTol, setQtyTol] = useState('0.00');
  const [priceTol, setPriceTol] = useState('0.00');
  const [roundingTol, setRoundingTol] = useState('0.00');
  const [roundingMode, setRoundingMode] = useState<'HALF_UP' | 'HALF_EVEN'>('HALF_UP');
  const [requirePo, setRequirePo] = useState(true);
  const [requireGrn, setRequireGrn] = useState(true);
  const [savingPolicy, setSavingPolicy] = useState(false);
  const [policyFeedback, setPolicyFeedback] = useState<string | null>(null);
  const [policyError, setPolicyError] = useState<string | null>(null);

  // Workspace & Retention State
  const [wsName, setWsName] = useState('');
  const [retentionDays, setRetentionDays] = useState('365');
  const [savingWs, setSavingWs] = useState(false);
  const [wsFeedback, setWsFeedback] = useState<string | null>(null);
  const [wsError, setWsError] = useState<string | null>(null);

  // Purge State
  const [purgeBatchId, setPurgeBatchId] = useState('');
  const [confirmPurge, setConfirmPurge] = useState(false);
  const [purging, setPurging] = useState(false);
  const [purgeFeedback, setPurgeFeedback] = useState<string | null>(null);

  // Members State
  const [memberEmail, setMemberEmail] = useState('');
  const [memberRole, setMemberRole] = useState<'ADMIN' | 'REVIEWER' | 'VIEWER'>('REVIEWER');
  const [addingMember, setAddingMember] = useState(false);
  const [memberError, setMemberError] = useState<string | null>(null);

  useEffect(() => {
    const bundle = settingsQuery.data;
    if (!bundle) return;
    setWsName(bundle.workspace.name);
    setRetentionDays(String(bundle.workspace.retention_days));
    if (bundle.active_policy) {
      setPolicyName(bundle.active_policy.name);
      setQtyTol(bundle.active_policy.qty_tolerance_pct);
      setPriceTol(bundle.active_policy.price_tolerance_pct);
      setRoundingTol(bundle.active_policy.amount_rounding_tolerance);
      setRoundingMode(
        bundle.active_policy.rounding_mode === 'HALF_EVEN' ? 'HALF_EVEN' : 'HALF_UP',
      );
      setRequirePo(bundle.active_policy.require_po_for_clearance);
      setRequireGrn(bundle.active_policy.require_grn_for_clearance);
    }
  }, [settingsQuery.data]);

  if (mode === 'anonymous') {
    return (
      <EmptyPanel
        title="Sign in or launch sample mode to view policy & retention settings"
        description="Configure strict tolerance rules, rounding policies, data retention days, and workspace team roles."
        actions={
          <>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => openAuthModal('signin')}
            >
              Sign in / Create workspace
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => enterSampleMode()}
            >
              Explore sample batch
            </button>
          </>
        }
      />
    );
  }

  if (settingsQuery.isLoading) {
    return <LoadingPanel label="Loading workspace settings and tolerance policy..." />;
  }

  if (settingsQuery.error) {
    return (
      <ErrorPanel
        message={(settingsQuery.error as Error).message}
        onRetry={() => settingsQuery.refetch()}
      />
    );
  }

  const bundle = settingsQuery.data!;
  const isAdmin = bundle.workspace.role === 'ADMIN';
  const canEditPolicy = bundle.workspace.is_sample || isAdmin;

  const handleSavePolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    setPolicyError(null);
    setPolicyFeedback(null);
    setSavingPolicy(true);
    try {
      const updated = await api.updatePolicy({
        name: policyName.trim() || null,
        qty_tolerance_pct: qtyTol || '0.00',
        price_tolerance_pct: priceTol || '0.00',
        amount_rounding_tolerance: roundingTol || '0.00',
        rounding_mode: roundingMode,
        require_po_for_clearance: requirePo,
        require_grn_for_clearance: requireGrn,
      });
      setPolicyFeedback(`Saved Policy v${updated.version} and logged audit entry.`);
      await queryClient.invalidateQueries({ queryKey: ['settings'] });
    } catch (err) {
      setPolicyError(err instanceof ApiError ? err.message : 'Unable to update policy.');
    } finally {
      setSavingPolicy(false);
    }
  };

  const handleSaveWorkspace = async (e: React.FormEvent) => {
    e.preventDefault();
    setWsError(null);
    setWsFeedback(null);
    setSavingWs(true);
    try {
      await api.updateWorkspace({
        name: wsName.trim(),
        retention_days: Math.max(1, Number(retentionDays) || 365),
      });
      setWsFeedback('Workspace settings & retention period updated.');
      await queryClient.invalidateQueries({ queryKey: ['settings'] });
    } catch (err) {
      setWsError(err instanceof ApiError ? err.message : 'Unable to update workspace.');
    } finally {
      setSavingWs(false);
    }
  };

  const handlePurge = async () => {
    setPurging(true);
    setWsError(null);
    setPurgeFeedback(null);
    try {
      const res = await api.purgeRetention(
        purgeBatchId ? { batch_id: purgeBatchId } : {},
      );
      setConfirmPurge(false);
      setPurgeBatchId('');
      setPurgeFeedback(
        `Retention purge complete: ${res.deleted_objects} source file objects and ${res.deleted_batches} batches deleted.`,
      );
      await queryClient.invalidateQueries({ queryKey: ['batches'] });
      await queryClient.invalidateQueries({ queryKey: ['cases'] });
    } catch (err) {
      setWsError(err instanceof ApiError ? err.message : 'Retention purge failed.');
    } finally {
      setPurging(false);
    }
  };

  const handleAddMember = async (e: React.FormEvent) => {
    e.preventDefault();
    setMemberError(null);
    setAddingMember(true);
    try {
      await api.addMember({ email: memberEmail.trim(), role: memberRole });
      setMemberEmail('');
      await queryClient.invalidateQueries({ queryKey: ['settings'] });
    } catch (err) {
      setMemberError(err instanceof ApiError ? err.message : 'Unable to add member.');
    } finally {
      setAddingMember(false);
    }
  };

  const roundingPreviewNum = Number(roundingTol) || 0;
  const flaggedPreviewNum = Number((roundingPreviewNum + 0.01).toFixed(2));

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
      <div className="page-header" style={{ marginBottom: 0 }}>
        <div>
          <h1 className="page-title">Settings, Tolerance Policy & Privacy</h1>
          <p className="page-subtitle">
            Workspace: <strong>{bundle.workspace.name}</strong> · Role:{' '}
            <span className="badge badge-indigo">{bundle.workspace.role}</span> · Timezone:{' '}
            {bundle.workspace.timezone}
          </p>
        </div>
      </div>

      {/* 1. Tolerance & Rounding Policy Editor */}
      <section className="card card-padded" style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <Scale size={18} color="var(--accent-indigo)" />
          <div>
            <h2 style={{ fontSize: '16px', fontWeight: 700 }}>
              Reconciliation Tolerance & Rounding Policy (
              {bundle.active_policy ? `Active v${bundle.active_policy.version}` : 'Default'})
            </h2>
            <p style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
              Changes create a new immutable policy version so historical match runs remain
              reproducible.
            </p>
          </div>
        </div>

        {/* Live Numeric Example */}
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(230px, 1fr))',
            gap: '12px',
          }}
        >
          <div
            style={{
              padding: '12px',
              borderRadius: 'var(--radius-sm)',
              background: 'var(--status-success-bg)',
              border: '1px solid var(--status-success-border)',
              fontSize: '12.5px',
            }}
          >
            <strong style={{ color: 'var(--status-success)' }}>
              Within Cap (₹{roundingPreviewNum.toFixed(2)}) → MATCHED
            </strong>
            <div style={{ marginTop: '4px' }}>
              With rounding tolerance <span className="tabular-nums">₹{roundingPreviewNum.toFixed(2)}</span>,
              a delta of <strong className="tabular-nums">₹{roundingPreviewNum.toFixed(2)}</strong>{' '}
              (e.g., ₹0.01 when cap is ₹0.01) clears cleanly.
            </div>
          </div>
          <div
            style={{
              padding: '12px',
              borderRadius: 'var(--radius-sm)',
              background: 'var(--status-critical-bg)',
              border: '1px solid var(--status-critical-border)',
              fontSize: '12.5px',
            }}
          >
            <strong style={{ color: 'var(--status-critical)' }}>
              Above Cap (₹{flaggedPreviewNum.toFixed(2)}) → NEEDS_REVIEW
            </strong>
            <div style={{ marginTop: '4px' }}>
              Any difference of <strong className="tabular-nums">₹{flaggedPreviewNum.toFixed(2)}</strong>{' '}
              (e.g., ₹0.02 when cap is ₹0.01) immediately flags <strong>TOTAL_MISMATCH</strong>.
            </div>
          </div>
        </div>

        <form onSubmit={handleSavePolicy} style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))',
              gap: '10px',
            }}
          >
            <div className="field">
              <label className="field-label" htmlFor="pol-name">
                Policy Name
              </label>
              <input
                id="pol-name"
                className="input"
                disabled={!canEditPolicy}
                value={policyName}
                onChange={(e) => setPolicyName(e.target.value)}
              />
            </div>
            <div className="field">
              <label className="field-label" htmlFor="pol-qty">
                Qty Tolerance (%)
              </label>
              <input
                id="pol-qty"
                type="number"
                step="0.01"
                min="0"
                className="input tabular-nums"
                disabled={!canEditPolicy}
                value={qtyTol}
                onChange={(e) => setQtyTol(e.target.value)}
              />
            </div>
            <div className="field">
              <label className="field-label" htmlFor="pol-price">
                Price Tolerance (%)
              </label>
              <input
                id="pol-price"
                type="number"
                step="0.01"
                min="0"
                className="input tabular-nums"
                disabled={!canEditPolicy}
                value={priceTol}
                onChange={(e) => setPriceTol(e.target.value)}
              />
            </div>
            <div className="field">
              <label className="field-label" htmlFor="pol-round-tol">
                Rounding Tolerance (₹)
              </label>
              <input
                id="pol-round-tol"
                type="number"
                step="0.01"
                min="0"
                className="input tabular-nums"
                disabled={!canEditPolicy}
                value={roundingTol}
                onChange={(e) => setRoundingTol(e.target.value)}
              />
            </div>
            <div className="field">
              <label className="field-label" htmlFor="pol-round-mode">
                Decimal Rounding Mode
              </label>
              <select
                id="pol-round-mode"
                className="select"
                disabled={!canEditPolicy}
                value={roundingMode}
                onChange={(e) =>
                  setRoundingMode(e.target.value === 'HALF_EVEN' ? 'HALF_EVEN' : 'HALF_UP')
                }
              >
                <option value="HALF_UP">HALF_UP (Standard GST)</option>
                <option value="HALF_EVEN">HALF_EVEN (Banker&apos;s)</option>
              </select>
            </div>
          </div>

          <div style={{ display: 'flex', gap: '20px', flexWrap: 'wrap' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '13.5px' }}>
              <input
                type="checkbox"
                disabled={!canEditPolicy}
                checked={requirePo}
                onChange={(e) => setRequirePo(e.target.checked)}
              />
              <span>Require Purchase Order for clearance</span>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '13.5px' }}>
              <input
                type="checkbox"
                disabled={!canEditPolicy}
                checked={requireGrn}
                onChange={(e) => setRequireGrn(e.target.checked)}
              />
              <span>Require Accepted GRN Receipt for clearance</span>
            </label>
          </div>

          {policyFeedback && (
            <div className="banner banner-success" role="status">
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <CheckCircle2 size={16} />
                <span>{policyFeedback}</span>
              </div>
            </div>
          )}
          {policyError && (
            <div className="banner banner-critical" role="alert">
              <span>{policyError}</span>
            </div>
          )}

          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={!canEditPolicy || savingPolicy}
            >
              {savingPolicy ? 'Saving policy...' : 'Save New Policy Version'}
            </button>
          </div>
        </form>
      </section>

      {/* 2. Workspace Retention & Purge (Admin Private Workspaces) */}
      <section className="card card-padded" style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <ShieldAlert size={18} color="var(--accent-indigo)" />
          <h2 style={{ fontSize: '16px', fontWeight: 700 }}>
            Workspace Settings & Data Retention Policy
          </h2>
        </div>

        {bundle.workspace.is_sample || !isAdmin ? (
          <div className="banner banner-warning">
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <AlertTriangle size={16} />
              <span>
                {bundle.workspace.is_sample
                  ? 'Sample workspace settings and retention purge require signing in to a private workspace (use "Reset Sample" in the top bar anytime).'
                  : 'Only workspace Admins can edit workspace name, retention window, or purge stored document files.'}
              </span>
            </div>
          </div>
        ) : (
          <>
            <form
              onSubmit={handleSaveWorkspace}
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))',
                gap: '10px',
                alignItems: 'end',
              }}
            >
              <div className="field">
                <label className="field-label" htmlFor="ws-name-input">
                  Workspace Name
                </label>
                <input
                  id="ws-name-input"
                  className="input"
                  required
                  minLength={2}
                  value={wsName}
                  onChange={(e) => setWsName(e.target.value)}
                />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="ws-retention">
                  Retention Window (Days, 1–3650)
                </label>
                <input
                  id="ws-retention"
                  type="number"
                  min={1}
                  max={3650}
                  className="input tabular-nums"
                  required
                  value={retentionDays}
                  onChange={(e) => setRetentionDays(e.target.value)}
                />
              </div>
              <button type="submit" className="btn btn-secondary" disabled={savingWs}>
                {savingWs ? 'Saving...' : 'Update Workspace'}
              </button>
            </form>

            {/* Retention Purge Controls */}
            <div
              style={{
                padding: '14px',
                borderRadius: 'var(--radius-md)',
                background: 'var(--bg-surface-muted)',
                border: '1px solid var(--border-slate)',
                display: 'flex',
                flexDirection: 'column',
                gap: '10px',
              }}
            >
              <div style={{ fontWeight: 600, fontSize: '13.5px' }}>
                On-Demand Retention Purge
              </div>
              <div
                style={{
                  display: 'flex',
                  gap: '10px',
                  alignItems: 'center',
                  flexWrap: 'wrap',
                }}
              >
                <select
                  aria-label="Purge scope"
                  className="select"
                  style={{ maxWidth: '320px' }}
                  value={purgeBatchId}
                  onChange={(e) => setPurgeBatchId(e.target.value)}
                >
                  <option value="">
                    Purge all expired records older than {retentionDays} days
                  </option>
                  {(batchesQuery.data ?? []).map((b) => (
                    <option key={b.id} value={b.id}>
                      Purge specific batch: {b.title}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="btn btn-danger btn-sm"
                  onClick={() => setConfirmPurge(true)}
                >
                  <Trash2 size={14} />
                  Purge Stored Objects & Records
                </button>
              </div>

              {confirmPurge && (
                <div className="banner banner-critical" role="alert">
                  <div>
                    <strong>Confirm Permanent Purge</strong> — This deletes stored PDFs/images
                    and selected batch records permanently.
                  </div>
                  <div style={{ display: 'flex', gap: '8px' }}>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setConfirmPurge(false)}
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      disabled={purging}
                      onClick={handlePurge}
                    >
                      {purging ? 'Purging...' : 'Confirm Purge'}
                    </button>
                  </div>
                </div>
              )}
            </div>
          </>
        )}

        {wsFeedback && (
          <div className="banner banner-success" role="status">
            <span>{wsFeedback}</span>
          </div>
        )}
        {purgeFeedback && (
          <div className="banner banner-success" role="status">
            <span>{purgeFeedback}</span>
          </div>
        )}
        {wsError && (
          <div className="banner banner-critical" role="alert">
            <span>{wsError}</span>
          </div>
        )}
      </section>

      {/* 3. Team Members */}
      <section className="card card-padded" style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <Users size={18} color="var(--accent-indigo)" />
          <h2 style={{ fontSize: '16px', fontWeight: 700 }}>
            Team Members ({bundle.members.length})
          </h2>
        </div>

        {!bundle.workspace.is_sample && isAdmin && (
          <form
            onSubmit={handleAddMember}
            style={{
              display: 'flex',
              gap: '10px',
              flexWrap: 'wrap',
              alignItems: 'end',
            }}
          >
            <div className="field" style={{ flex: '1 1 240px' }}>
              <label className="field-label" htmlFor="mem-email">
                Registered User Email
              </label>
              <input
                id="mem-email"
                type="email"
                className="input"
                required
                value={memberEmail}
                onChange={(e) => setMemberEmail(e.target.value)}
                placeholder="colleague@company.in"
              />
            </div>
            <div className="field" style={{ minWidth: '150px' }}>
              <label className="field-label" htmlFor="mem-role">
                Role
              </label>
              <select
                id="mem-role"
                className="select"
                value={memberRole}
                onChange={(e) =>
                  setMemberRole(e.target.value as 'ADMIN' | 'REVIEWER' | 'VIEWER')
                }
              >
                <option value="ADMIN">ADMIN</option>
                <option value="REVIEWER">REVIEWER</option>
                <option value="VIEWER">VIEWER</option>
              </select>
            </div>
            <button type="submit" className="btn btn-primary" disabled={addingMember}>
              <UserPlus size={15} />
              {addingMember ? 'Adding...' : 'Add / Update Member'}
            </button>
          </form>
        )}

        {memberError && (
          <div className="banner banner-critical" role="alert">
            <span>{memberError}</span>
          </div>
        )}

        <div className="card" style={{ overflow: 'hidden' }}>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Email</th>
                  <th>Role</th>
                  <th>Joined (IST)</th>
                </tr>
              </thead>
              <tbody>
                {bundle.members.length === 0 ? (
                  <tr>
                    <td colSpan={4} style={{ color: 'var(--ink-secondary)' }}>
                      Sample workspace runs in an isolated single-reviewer session.
                    </td>
                  </tr>
                ) : (
                  bundle.members.map((m) => (
                    <tr key={m.id}>
                      <td style={{ fontWeight: 600 }}>{m.full_name}</td>
                      <td>{m.email}</td>
                      <td>
                        <span className="badge badge-indigo">{m.role}</span>
                      </td>
                      <td style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>
                        {formatIstDateTime(m.created_at)}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      {/* 4. Privacy & Data Processing Disclosure */}
      <section className="card card-padded">
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '12px' }}>
          <Lock size={18} color="var(--status-success)" />
          <h2 style={{ fontSize: '16px', fontWeight: 700 }}>
            Privacy & Data Processing Disclosure
          </h2>
        </div>
        <dl
          style={{
            margin: 0,
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))',
            gap: '12px',
          }}
        >
          <div
            style={{
              padding: '12px',
              borderRadius: 'var(--radius-sm)',
              background: 'var(--bg-surface-muted)',
              border: '1px solid var(--border-slate)',
            }}
          >
            <dt style={{ fontWeight: 700, fontSize: '12.5px' }}>Client-Side OCR</dt>
            <dd style={{ margin: '4px 0 0', fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
              {bundle.privacy_disclosure.ocr_processing}
            </dd>
          </div>
          <div
            style={{
              padding: '12px',
              borderRadius: 'var(--radius-sm)',
              background: 'var(--bg-surface-muted)',
              border: '1px solid var(--border-slate)',
            }}
          >
            <dt style={{ fontWeight: 700, fontSize: '12.5px' }}>Deterministic Engine</dt>
            <dd style={{ margin: '4px 0 0', fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
              {bundle.privacy_disclosure.pdf_and_matching}
            </dd>
          </div>
          <div
            style={{
              padding: '12px',
              borderRadius: 'var(--radius-sm)',
              background: 'var(--bg-surface-muted)',
              border: '1px solid var(--border-slate)',
            }}
          >
            <dt style={{ fontWeight: 700, fontSize: '12.5px' }}>External LLM Calls</dt>
            <dd style={{ margin: '4px 0 0', fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
              {bundle.privacy_disclosure.llm_default}
            </dd>
          </div>
          <div
            style={{
              padding: '12px',
              borderRadius: 'var(--radius-sm)',
              background: 'var(--bg-surface-muted)',
              border: '1px solid var(--border-slate)',
            }}
          >
            <dt style={{ fontWeight: 700, fontSize: '12.5px' }}>Retention & Deletion</dt>
            <dd style={{ margin: '4px 0 0', fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
              {bundle.privacy_disclosure.deletion_policy}
            </dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
