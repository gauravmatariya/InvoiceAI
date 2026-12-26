import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CheckCircle2,
  ClipboardCopy,
  Edit3,
  Eye,
  FileCheck2,
  History,
  MessageSquare,
  PackagePlus,
  PauseCircle,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  UserCheck,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api, ApiError } from '../lib/api';
import {
  formatCurrency,
  formatIstDate,
  formatIstDateTime,
  formatQty,
  parseDecimal,
} from '../lib/format';
import type {
  ReconciledLineResult,
  SourceFileOut,
  SourcePointer,
} from '../types/api';
import { EvidenceViewer } from '../components/EvidenceViewer';
import { ExtractionEditorModal } from '../components/ExtractionEditorModal';
import {
  CaseStatusBadge,
  ReasonBadge,
  SeverityBadge,
  UnknownExposureBadge,
} from '../components/StatusBadges';
import {
  ErrorPanel,
  LoadingPanel,
  StaleConflictBanner,
} from '../components/UiStates';

export function CaseDetailPage() {
  const { caseId } = useParams<{ caseId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { mode, activeOrganization } = useAuth();

  const backToQueueUrl = `/exceptions${location.search}`;

  const caseQuery = useQuery({
    queryKey: ['case-detail', mode, activeOrganization?.id, caseId],
    queryFn: () => api.getCase(caseId!),
    enabled: Boolean(caseId) && mode !== 'anonymous',
  });

  const settingsQuery = useQuery({
    queryKey: ['settings', mode, activeOrganization?.id],
    queryFn: () => api.getSettings(),
    enabled: mode !== 'anonymous',
  });

  const caseData = caseQuery.data;

  // Evidence Viewer State
  const [activeFileId, setActiveFileId] = useState<string | null>(null);
  const [activePointer, setActivePointer] = useState<SourcePointer | null>(null);
  const [mobilePane, setMobilePane] = useState<'review' | 'evidence'>('review');

  // Action Forms & Unsaved State
  const [activeActionTab, setActiveActionTab] = useState<
    'receipt' | 'resolve' | 'clarify' | 'hold' | 'assign'
  >('receipt');
  const [actionReason, setActionReason] = useState('');
  const [assigneeId, setAssigneeId] = useState('');
  const [clarificationDraft, setClarificationDraft] = useState('');
  const [copiedDraft, setCopiedDraft] = useState(false);

  // Attach Receipt State
  const [grnNumber, setGrnNumber] = useState('');
  const [grnPoNumber, setGrnPoNumber] = useState('');
  const [grnSku, setGrnSku] = useState('');
  const [grnQty, setGrnQty] = useState('');
  const [grnUnit, setGrnUnit] = useState('PCS');
  const [grnEventDate, setGrnEventDate] = useState(() =>
    new Date().toISOString().slice(0, 10),
  );

  const [submittingAction, setSubmittingAction] = useState(false);
  const [actionFeedback, setActionFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [conflictError, setConflictError] = useState<string | null>(null);

  // Extraction Correction Modal
  const [editingSourceFile, setEditingSourceFile] = useState<SourceFileOut | null>(null);

  // Unsaved Navigation Guard
  const [pendingLeaveUrl, setPendingLeaveUrl] = useState<string | null>(null);
  const actionsSectionRef = useRef<HTMLElement | null>(null);

  const hasUnsavedDraft = useMemo(() => {
    return (
      actionReason.trim().length > 0 ||
      grnNumber.trim().length > 0
    );
  }, [actionReason, grnNumber]);

  useEffect(() => {
    if (!hasUnsavedDraft) return;
    const handler = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [hasUnsavedDraft]);

  // Pre-fill defaults when case data loads
  useEffect(() => {
    if (!caseData) return;
    if (!activeFileId && caseData.source_files.length > 0) {
      const invoiceFile =
        caseData.source_files.find(
          (f) => (f.detected_doc_type || f.declared_doc_type) === 'INVOICE',
        ) ?? caseData.source_files[0];
      if (invoiceFile) setActiveFileId(invoiceFile.id);
    }

    const firstProblemLine =
      caseData.lines.find((l) => (parseDecimal(l.unsupported_qty) ?? 0) > 0) ??
      caseData.lines[0];

    if (firstProblemLine) {
      setGrnPoNumber(caseData.po_number || '');
      setGrnSku(firstProblemLine.matched_po_sku || firstProblemLine.sku_norm || firstProblemLine.sku_raw || '');
      setGrnUnit(firstProblemLine.unit_norm || firstProblemLine.unit_raw || 'PCS');
      const shortfall = parseDecimal(firstProblemLine.unsupported_qty);
      if (shortfall && shortfall > 0) {
        setGrnQty(String(shortfall));
      }
    }

    if (!clarificationDraft) {
      setClarificationDraft(
        caseData.clarification_draft ||
          `Hello ${caseData.supplier_name} Accounts Team,\n\nWe are reviewing Invoice ${caseData.invoice_number} (PO: ${caseData.po_number || 'N/A'}).\nDiscrepancy noted: ${caseData.summary_explanation}\n\nPlease share the supporting delivery challan / revised credit note or confirm accepted quantity so we can release payment.\n\nRegards,\nAccounts Payable Team`,
      );
    }

    if (caseData.assigned_to_user_id && !assigneeId) {
      setAssigneeId(caseData.assigned_to_user_id);
    }
  }, [caseData, activeFileId, clarificationDraft, assigneeId]);

  const handleNavigateBack = (e: React.MouseEvent) => {
    if (hasUnsavedDraft) {
      e.preventDefault();
      setPendingLeaveUrl(backToQueueUrl);
    }
  };

  const focusSourcePointer = (ptr: SourcePointer | null | undefined) => {
    if (!ptr) return;
    if (ptr.source_file_id) {
      setActiveFileId(ptr.source_file_id);
    }
    setActivePointer(ptr);
    setMobilePane('evidence');
  };

  const handleReloadLatest = async () => {
    setConflictError(null);
    setActionError(null);
    await caseQuery.refetch();
  };

  const handleApiError = (err: unknown) => {
    if (err instanceof ApiError && err.status === 409) {
      setConflictError(err.message);
      setActionError(null);
      return;
    }
    setActionError(
      err instanceof ApiError ? err.message : 'Unable to apply action. Please retry.',
    );
  };

  const refreshAfterMutation = async () => {
    await queryClient.invalidateQueries({ queryKey: ['case-detail', mode, activeOrganization?.id, caseId] });
    await queryClient.invalidateQueries({ queryKey: ['cases'] });
    await queryClient.invalidateQueries({ queryKey: ['overview'] });
  };

  const handleCaseAction = async (
    action: 'ASSIGN' | 'HOLD' | 'REQUEST_CLARIFICATION' | 'RESOLVE_OVERRIDE' | 'REOPEN',
    e?: React.FormEvent,
  ) => {
    e?.preventDefault();
    if (!caseData) return;

    if (action === 'RESOLVE_OVERRIDE' && actionReason.trim().length < 3) {
      setActionError('A clear written reason is mandatory to override and resolve an exception.');
      return;
    }

    setSubmittingAction(true);
    setActionError(null);
    setActionFeedback(null);
    setConflictError(null);

    try {
      await api.performCaseAction(caseData.id, {
        action,
        expected_version: caseData.version,
        reason:
          actionReason.trim() ||
          (action === 'REQUEST_CLARIFICATION'
            ? 'Clarification draft prepared for supplier'
            : action === 'HOLD'
              ? 'Placed on hold pending verification'
              : action === 'ASSIGN'
                ? 'Assigned for AP review'
                : 'Reopened for re-verification'),
        assigned_to_user_id: action === 'ASSIGN' ? assigneeId || null : undefined,
        clarification_draft:
          action === 'REQUEST_CLARIFICATION' ? clarificationDraft : undefined,
      });
      setActionReason('');
      setActionFeedback(`Action ${action} saved and recorded in audit trail.`);
      await refreshAfterMutation();
    } catch (err) {
      handleApiError(err);
    } finally {
      setSubmittingAction(false);
    }
  };

  const handleAttachReceipt = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!caseData) return;
    setSubmittingAction(true);
    setActionError(null);
    setActionFeedback(null);
    setConflictError(null);

    try {
      await api.attachReceipt(caseData.id, {
        grn_number: grnNumber.trim() || `GRN-${caseData.po_number || 'SUPP'}-2`,
        po_number: grnPoNumber.trim() || caseData.po_number || undefined,
        sku: grnSku.trim() || undefined,
        quantity: grnQty.trim(),
        unit: grnUnit.trim() || 'PCS',
        event_type: 'ACCEPTED',
        event_date: grnEventDate || undefined,
        expected_version: caseData.version,
      });
      setGrnNumber('');
      setActionFeedback(
        'Missing receipt recorded and deterministic 3-way reconciliation rerun immediately.',
      );
      await refreshAfterMutation();
    } catch (err) {
      handleApiError(err);
    } finally {
      setSubmittingAction(false);
    }
  };

  const handleRerunMatch = async () => {
    if (!caseData) return;
    setSubmittingAction(true);
    setActionError(null);
    setActionFeedback(null);
    setConflictError(null);
    try {
      await api.rerunCase(caseData.id, caseData.version);
      setActionFeedback('Reconciliation match rerun completed.');
      await refreshAfterMutation();
    } catch (err) {
      handleApiError(err);
    } finally {
      setSubmittingAction(false);
    }
  };

  const handleCopyDraft = async () => {
    try {
      await navigator.clipboard.writeText(clarificationDraft);
      setCopiedDraft(true);
      window.setTimeout(() => setCopiedDraft(false), 1800);
    } catch {
      setActionError('Clipboard unavailable. Select and copy the draft text manually.');
    }
  };

  if (caseQuery.isLoading) {
    return <LoadingPanel label="Loading case comparison and source evidence..." />;
  }

  if (caseQuery.error) {
    return (
      <ErrorPanel
        message={(caseQuery.error as Error).message}
        onRetry={() => caseQuery.refetch()}
      />
    );
  }

  if (!caseData) return null;

  const invoiceFile =
    caseData.source_files.find(
      (f) => (f.detected_doc_type || f.declared_doc_type) === 'INVOICE',
    ) ?? caseData.source_files[0] ?? null;

  const hdr = caseData.header_extraction || {};

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px', paddingBottom: '56px' }}>
      {/* Breadcrumb & Header */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '10px',
          flexWrap: 'wrap',
        }}
      >
        <Link
          to={backToQueueUrl}
          onClick={handleNavigateBack}
          className="btn btn-secondary btn-sm"
        >
          <ArrowLeft size={14} />
          Back to Exception Queue
        </Link>

        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          {invoiceFile && (
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setEditingSourceFile(invoiceFile)}
            >
              <Edit3 size={14} />
              Correct Extraction
            </button>
          )}
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={submittingAction}
            onClick={handleRerunMatch}
          >
            <RefreshCw size={14} />
            Rerun Match
          </button>
        </div>
      </div>

      {/* Unsaved Edit Guard Dialog */}
      {pendingLeaveUrl && (
        <div className="banner banner-warning" role="alert">
          <div>
            <strong>Unsaved review edits</strong> — You have unsubmitted text in the review panel.
            Leave this case and discard your draft?
          </div>
          <div style={{ display: 'flex', gap: '8px' }}>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setPendingLeaveUrl(null)}
            >
              Stay on case
            </button>
            <button
              type="button"
              className="btn btn-danger btn-sm"
              onClick={() => navigate(pendingLeaveUrl)}
            >
              Discard & leave
            </button>
          </div>
        </div>
      )}

      {/* 409 Optimistic Concurrency Banner */}
      {conflictError && (
        <StaleConflictBanner message={conflictError} onReload={handleReloadLatest} />
      )}

      {/* Case Header Card */}
      <section className="card card-padded">
        <div
          style={{
            display: 'flex',
            alignItems: 'flex-start',
            justifyContent: 'space-between',
            gap: '14px',
            flexWrap: 'wrap',
          }}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
              <h1 style={{ fontSize: '21px', fontWeight: 700, letterSpacing: '-0.02em' }}>
                {caseData.invoice_number}
              </h1>
              <CaseStatusBadge status={caseData.status} isStale={caseData.is_stale} />
              <SeverityBadge severity={caseData.severity} />
              {caseData.exposure_unknown && <UnknownExposureBadge />}
              <span className="badge badge-neutral mono">
                Case v{caseData.version} · Policy v{caseData.policy_version}
              </span>
            </div>
            <div style={{ fontSize: '13.5px', color: 'var(--ink-secondary)' }}>
              <strong>{caseData.supplier_name}</strong> · PO:{' '}
              <span className="mono">{caseData.po_number || 'Missing PO'}</span> · Date:{' '}
              {formatIstDate(caseData.doc_date)} · FY {caseData.financial_year || '—'}
            </div>
          </div>

          <div
            style={{
              display: 'flex',
              gap: '20px',
              flexWrap: 'wrap',
              alignItems: 'center',
            }}
          >
            <div style={{ textAlign: 'right' }}>
              <div style={{ fontSize: '11.5px', color: 'var(--ink-secondary)' }}>Billed Total</div>
              <div className="tabular-nums" style={{ fontSize: '18px', fontWeight: 700 }}>
                {formatCurrency(caseData.billed_amount, caseData.currency)}
              </div>
            </div>
            <div style={{ textAlign: 'right' }}>
              <div style={{ fontSize: '11.5px', color: 'var(--ink-secondary)' }}>
                Known Exposure
              </div>
              <div
                className="tabular-nums"
                style={{
                  fontSize: '18px',
                  fontWeight: 700,
                  color:
                    (parseDecimal(caseData.known_exposure_amount) ?? 0) > 0
                      ? 'var(--status-critical)'
                      : 'var(--status-success)',
                }}
              >
                {formatCurrency(caseData.known_exposure_amount, caseData.currency)}
              </div>
            </div>
            {(parseDecimal(caseData.favourable_variance_amount) ?? 0) > 0 && (
              <div style={{ textAlign: 'right' }}>
                <div style={{ fontSize: '11.5px', color: 'var(--ink-secondary)' }}>
                  Favourable Diff
                </div>
                <div
                  className="tabular-nums"
                  style={{ fontSize: '16px', fontWeight: 600, color: 'var(--status-success)' }}
                >
                  -{formatCurrency(caseData.favourable_variance_amount, caseData.currency)}
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Plain-English Summary Callout */}
        <div
          style={{
            marginTop: '14px',
            padding: '12px 14px',
            borderRadius: 'var(--radius-md)',
            background:
              caseData.status === 'MATCHED'
                ? 'var(--status-success-bg)'
                : caseData.status === 'RESOLVED_OVERRIDE'
                  ? 'var(--accent-indigo-soft)'
                  : 'var(--bg-surface-muted)',
            border: '1px solid var(--border-slate)',
          }}
        >
          <div style={{ fontWeight: 600, fontSize: '14px', color: 'var(--ink-primary)' }}>
            {caseData.summary_explanation}
          </div>
          {caseData.resolution_reason && (
            <div style={{ marginTop: '4px', fontSize: '13px', color: 'var(--ink-secondary)' }}>
              <strong>Resolution note:</strong> {caseData.resolution_reason}
            </div>
          )}
          {caseData.duplicate_status !== 'UNIQUE' && (
            <div
              style={{
                marginTop: '6px',
                fontSize: '12.5px',
                fontWeight: 600,
                color: 'var(--status-warning)',
              }}
            >
              Duplicate Status: {caseData.duplicate_status}
            </div>
          )}
          {caseData.unknown_reasons.length > 0 && (
            <div
              style={{
                marginTop: '6px',
                fontSize: '12.5px',
                color: 'var(--status-warning)',
              }}
            >
              <strong>Unknown exposure reasons:</strong> {caseData.unknown_reasons.join(' · ')}
            </div>
          )}
        </div>
      </section>

      {/* Mobile View Switcher (<= 1023px) */}
      <div
        className="case-mobile-switcher no-print"
        role="tablist"
        aria-label="Mobile view switcher"
      >
        <button
          type="button"
          role="tab"
          aria-selected={mobilePane === 'review'}
          className={`btn ${mobilePane === 'review' ? 'btn-primary' : 'btn-secondary'}`}
          style={{ flex: 1 }}
          onClick={() => setMobilePane('review')}
        >
          Comparison & Actions
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mobilePane === 'evidence'}
          className={`btn ${mobilePane === 'evidence' ? 'btn-primary' : 'btn-secondary'}`}
          style={{ flex: 1 }}
          onClick={() => setMobilePane('evidence')}
        >
          <Eye size={15} />
          Evidence ({caseData.source_files.length})
        </button>
      </div>

      {/* Desktop Split View */}
      <div className="case-split-grid">
        {/* LEFT: Comparison Grid, Actions, Audit Timeline */}
        <div
          className={mobilePane === 'evidence' ? 'case-mobile-hidden' : ''}
          style={{ display: 'flex', flexDirection: 'column', gap: '16px', minWidth: 0 }}
        >
          {/* Line-by-line Deterministic Comparison */}
          <section className="card" style={{ overflow: 'hidden' }}>
            <div
              style={{
                padding: '14px 16px',
                borderBottom: '1px solid var(--border-slate)',
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: '8px',
                flexWrap: 'wrap',
              }}
            >
              <div>
                <h2 style={{ fontSize: '15px', fontWeight: 700 }}>
                  Line-by-Line Three-Way Comparison
                </h2>
                <p style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>
                  Click any line or source pointer to jump directly to the invoice, PO, or GRN
                  evidence on the right.
                </p>
              </div>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: '1px', background: 'var(--border-slate)' }}>
              {caseData.lines.map((line: ReconciledLineResult) => (
                <div
                  key={line.invoice_line_id}
                  style={{
                    background: 'var(--bg-surface)',
                    padding: '14px 16px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '10px',
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'flex-start',
                      gap: '10px',
                      flexWrap: 'wrap',
                    }}
                  >
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                        <span className="badge badge-neutral">Line {line.line_number}</span>
                        <span className="mono" style={{ fontWeight: 700 }}>
                          {line.sku_raw || line.sku_norm || 'No SKU'}
                        </span>
                        {line.matched_via && (
                          <span className="badge badge-indigo">
                            via {line.matched_via}
                            {line.alias_label ? ` (${line.alias_label})` : ''}
                          </span>
                        )}
                      </div>
                      <div style={{ marginTop: '4px', fontSize: '13px', color: 'var(--ink-secondary)' }}>
                        {line.description_raw || '—'}
                      </div>
                    </div>

                    <div style={{ textAlign: 'right' }}>
                      <div style={{ fontSize: '11.5px', color: 'var(--ink-secondary)' }}>
                        Line Known Exposure
                      </div>
                      <div
                        className="tabular-nums"
                        style={{
                          fontWeight: 700,
                          color:
                            (parseDecimal(line.line_known_exposure) ?? 0) > 0
                              ? 'var(--status-critical)'
                              : 'var(--status-success)',
                        }}
                      >
                        {formatCurrency(line.line_known_exposure, caseData.currency)}
                      </div>
                    </div>
                  </div>

                  {/* Quantitative Comparison Grid */}
                  <div
                    style={{
                      display: 'grid',
                      gridTemplateColumns: 'repeat(auto-fit, minmax(110px, 1fr))',
                      gap: '8px',
                      padding: '10px',
                      borderRadius: 'var(--radius-sm)',
                      background: 'var(--bg-surface-muted)',
                      border: '1px solid var(--border-slate)',
                      fontSize: '12px',
                    }}
                  >
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Ordered Qty</div>
                      <div className="tabular-nums" style={{ fontWeight: 600 }}>
                        {formatQty(line.ordered_qty)} {line.unit_norm || line.unit_raw || ''}
                      </div>
                    </div>
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Accepted GRN</div>
                      <div className="tabular-nums" style={{ fontWeight: 600 }}>
                        {formatQty(line.accepted_qty)}
                      </div>
                    </div>
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Prev. Billed</div>
                      <div className="tabular-nums" style={{ fontWeight: 600 }}>
                        {formatQty(line.previously_billed_qty)}
                      </div>
                    </div>
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Current Billed</div>
                      <div className="tabular-nums" style={{ fontWeight: 700 }}>
                        {formatQty(line.current_billed_qty)} {line.unit_raw || ''}
                      </div>
                    </div>
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Expected Rate</div>
                      <div className="tabular-nums" style={{ fontWeight: 600 }}>
                        {formatCurrency(line.expected_rate, caseData.currency)}
                      </div>
                    </div>
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Actual Rate</div>
                      <div className="tabular-nums" style={{ fontWeight: 700 }}>
                        {formatCurrency(line.actual_rate, caseData.currency)}
                      </div>
                    </div>
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Qty Exposure</div>
                      <div className="tabular-nums" style={{ fontWeight: 600 }}>
                        {formatCurrency(line.qty_exposure, caseData.currency)}
                      </div>
                    </div>
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Rate Exposure</div>
                      <div className="tabular-nums" style={{ fontWeight: 600 }}>
                        {formatCurrency(line.rate_exposure, caseData.currency)}
                      </div>
                    </div>
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Tax</div>
                      <div className="tabular-nums" style={{ fontWeight: 600 }}>
                        {formatCurrency(line.tax_amount, caseData.currency)}
                      </div>
                    </div>
                  </div>

                  {/* Explanation + Reason Chips + Evidence Pointers */}
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: '8px',
                      flexWrap: 'wrap',
                    }}
                  >
                    <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap', alignItems: 'center' }}>
                      {line.reason_codes.map((r) => (
                        <ReasonBadge key={r} reason={r} />
                      ))}
                      {line.exposure_unknown && <UnknownExposureBadge />}
                      <span style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
                        {line.explanation}
                      </span>
                    </div>

                    <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                      {line.invoice_source && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => focusSourcePointer(line.invoice_source)}
                        >
                          Invoice Evidence
                        </button>
                      )}
                      {line.po_source && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => focusSourcePointer(line.po_source)}
                        >
                          PO Evidence
                        </button>
                      )}
                      {line.grn_sources.map((gPtr, gIdx) => (
                        <button
                          key={gIdx}
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => focusSourcePointer(gPtr)}
                        >
                          GRN #{gIdx + 1}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* AI TF-IDF SKU Candidate Suggestions */}
                  {line.sku_candidates.length > 0 && (
                    <div
                      style={{
                        padding: '10px 12px',
                        borderRadius: 'var(--radius-sm)',
                        background: 'var(--accent-indigo-soft)',
                        border: '1px solid var(--accent-indigo-border)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: '6px',
                      }}
                    >
                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: '6px',
                          fontSize: '12px',
                          fontWeight: 700,
                          color: 'var(--accent-indigo)',
                        }}
                      >
                        <Sparkles size={14} />
                        <span>AI SKU Candidate Suggestions (TF-IDF Char N-gram + Attribute Gate)</span>
                      </div>
                      {line.sku_candidates.map((cand) => (
                        <div
                          key={cand.purchase_order_line_id}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: '8px',
                            flexWrap: 'wrap',
                            fontSize: '12px',
                            background: 'var(--bg-surface)',
                            padding: '6px 10px',
                            borderRadius: '6px',
                            border: '1px solid var(--border-slate)',
                          }}
                        >
                          <div>
                            <strong className="mono">{cand.sku_norm}</strong> · {cand.description}
                            {cand.evidence.length > 0 && (
                              <div style={{ color: 'var(--ink-secondary)', marginTop: '2px' }}>
                                Evidence: {cand.evidence.join(' | ')}
                              </div>
                            )}
                          </div>
                          <div style={{ display: 'flex', gap: '6px', alignItems: 'center' }}>
                            <span className="badge badge-neutral tabular-nums">
                              Score {(cand.score * 100).toFixed(0)}%
                            </span>
                            {!cand.attribute_compatible && (
                              <span className="badge badge-critical">Attribute mismatch</span>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </section>

          {/* Header & Tax Verification Summary */}
          <section className="card card-padded">
            <h2 style={{ fontSize: '14.5px', fontWeight: 700, marginBottom: '10px' }}>
              Invoice Header & Tax Arithmetic Verification
            </h2>
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))',
                gap: '10px',
                fontSize: '12.5px',
              }}
            >
              <div>
                <div style={{ color: 'var(--ink-secondary)' }}>Subtotal</div>
                <div className="tabular-nums" style={{ fontWeight: 600 }}>
                  {formatCurrency(hdr.subtotal as string, caseData.currency)}
                </div>
              </div>
              <div>
                <div style={{ color: 'var(--ink-secondary)' }}>CGST / SGST / IGST</div>
                <div className="tabular-nums" style={{ fontWeight: 600 }}>
                  {formatCurrency(hdr.cgst_amount as string, caseData.currency)} /{' '}
                  {formatCurrency(hdr.sgst_amount as string, caseData.currency)} /{' '}
                  {formatCurrency(hdr.igst_amount as string, caseData.currency)}
                </div>
              </div>
              <div>
                <div style={{ color: 'var(--ink-secondary)' }}>Stated Tax Total</div>
                <div className="tabular-nums" style={{ fontWeight: 600 }}>
                  {formatCurrency(hdr.stated_tax_total as string, caseData.currency)}
                </div>
              </div>
              <div>
                <div style={{ color: 'var(--ink-secondary)' }}>Other Charges / Disc.</div>
                <div className="tabular-nums" style={{ fontWeight: 600 }}>
                  +{formatCurrency(hdr.other_charges as string, caseData.currency)} / -
                  {formatCurrency(hdr.discount_amount as string, caseData.currency)}
                </div>
              </div>
              <div>
                <div style={{ color: 'var(--ink-secondary)' }}>Grand Total</div>
                <div className="tabular-nums" style={{ fontWeight: 700 }}>
                  {formatCurrency(hdr.grand_total as string, caseData.currency)}
                </div>
              </div>
            </div>
          </section>

          {/* Review Actions Workbench */}
          <section ref={actionsSectionRef} className="card card-padded">
            <h2 style={{ fontSize: '15px', fontWeight: 700, marginBottom: '12px' }}>
              Reviewer Actions & Discrepancy Resolution
            </h2>

            <div
              role="tablist"
              aria-label="Case action tabs"
              style={{
                display: 'flex',
                gap: '6px',
                flexWrap: 'wrap',
                marginBottom: '14px',
              }}
            >
              <button
                type="button"
                role="tab"
                aria-selected={activeActionTab === 'receipt'}
                className={`btn btn-sm ${activeActionTab === 'receipt' ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setActiveActionTab('receipt')}
              >
                <PackagePlus size={14} />
                Attach Missing Receipt
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeActionTab === 'resolve'}
                className={`btn btn-sm ${activeActionTab === 'resolve' ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setActiveActionTab('resolve')}
              >
                <ShieldCheck size={14} />
                Resolve Override
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeActionTab === 'clarify'}
                className={`btn btn-sm ${activeActionTab === 'clarify' ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setActiveActionTab('clarify')}
              >
                <MessageSquare size={14} />
                Request Clarification
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeActionTab === 'hold'}
                className={`btn btn-sm ${activeActionTab === 'hold' ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setActiveActionTab('hold')}
              >
                <PauseCircle size={14} />
                Hold / Reopen
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeActionTab === 'assign'}
                className={`btn btn-sm ${activeActionTab === 'assign' ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setActiveActionTab('assign')}
              >
                <UserCheck size={14} />
                Assign Reviewer
              </button>
            </div>

            {actionFeedback && (
              <div className="banner banner-success" role="status" style={{ marginBottom: '12px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <CheckCircle2 size={16} />
                  <span>{actionFeedback}</span>
                </div>
              </div>
            )}

            {actionError && (
              <div className="banner banner-critical" role="alert" style={{ marginBottom: '12px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <AlertTriangle size={16} />
                  <span>{actionError}</span>
                </div>
              </div>
            )}

            {/* 1. Attach Missing Receipt */}
            {activeActionTab === 'receipt' && (
              <form
                onSubmit={handleAttachReceipt}
                style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
              >
                <p style={{ fontSize: '13px', color: 'var(--ink-secondary)' }}>
                  Record a verified goods receipt (GRN) for remaining units (for example, adding{' '}
                  <strong>20 accepted units</strong> against <strong>PO-1042</strong>) and
                  immediately rerun deterministic 3-way matching.
                </p>
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))',
                    gap: '10px',
                  }}
                >
                  <div className="field">
                    <label className="field-label" htmlFor="grn-num">
                      GRN Number
                    </label>
                    <input
                      id="grn-num"
                      className="input"
                      value={grnNumber}
                      onChange={(e) => setGrnNumber(e.target.value)}
                      placeholder={`GRN-${caseData.po_number || '1042'}-B`}
                      required
                    />
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="grn-po">
                      PO Number
                    </label>
                    <input
                      id="grn-po"
                      className="input"
                      value={grnPoNumber}
                      onChange={(e) => setGrnPoNumber(e.target.value)}
                      required
                    />
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="grn-sku">
                      SKU
                    </label>
                    <input
                      id="grn-sku"
                      className="input mono"
                      value={grnSku}
                      onChange={(e) => setGrnSku(e.target.value)}
                      required
                    />
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="grn-qty">
                      Accepted Qty
                    </label>
                    <input
                      id="grn-qty"
                      type="number"
                      step="0.01"
                      min="0.01"
                      className="input tabular-nums"
                      value={grnQty}
                      onChange={(e) => setGrnQty(e.target.value)}
                      required
                    />
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="grn-unit">
                      Unit
                    </label>
                    <input
                      id="grn-unit"
                      className="input"
                      value={grnUnit}
                      onChange={(e) => setGrnUnit(e.target.value)}
                      required
                    />
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="grn-date">
                      Receipt Date
                    </label>
                    <input
                      id="grn-date"
                      type="date"
                      className="input"
                      value={grnEventDate}
                      onChange={(e) => setGrnEventDate(e.target.value)}
                    />
                  </div>
                </div>
                <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                  <button type="submit" className="btn btn-primary" disabled={submittingAction}>
                    <FileCheck2 size={15} />
                    {submittingAction ? 'Recording & rerunning...' : 'Attach Receipt & Rerun Match'}
                  </button>
                </div>
              </form>
            )}

            {/* 2. Resolve Override */}
            {activeActionTab === 'resolve' && (
              <form
                onSubmit={(e) => void handleCaseAction('RESOLVE_OVERRIDE', e)}
                style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
              >
                <p style={{ fontSize: '13px', color: 'var(--ink-secondary)' }}>
                  Manual approval marks the case as <strong>RESOLVED_OVERRIDE</strong> (visually
                  distinct from strict <strong>MATCHED</strong>) with an immutable audit entry.
                </p>
                <div className="field">
                  <label className="field-label" htmlFor="resolve-reason">
                    Mandatory Override Justification
                  </label>
                  <textarea
                    id="resolve-reason"
                    className="textarea"
                    required
                    minLength={3}
                    value={actionReason}
                    onChange={(e) => setActionReason(e.target.value)}
                    placeholder="e.g., Procurement Head approved ₹20/unit surcharge for urgent dispatch on email ref #882."
                  />
                </div>
                <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                  <button type="submit" className="btn btn-primary" disabled={submittingAction}>
                    <ShieldCheck size={15} />
                    {submittingAction ? 'Saving override...' : 'Resolve with Override Reason'}
                  </button>
                </div>
              </form>
            )}

            {/* 3. Request Clarification (Copyable Draft — Never sends external email) */}
            {activeActionTab === 'clarify' && (
              <form
                onSubmit={(e) => void handleCaseAction('REQUEST_CLARIFICATION', e)}
                style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
              >
                <p style={{ fontSize: '13px', color: 'var(--ink-secondary)' }}>
                  Prepare a supplier clarification note. <strong>Safety notice:</strong> InvoiceAI
                  never sends external supplier emails automatically—copy the text below into your
                  mail client.
                </p>
                <div className="field">
                  <label className="field-label" htmlFor="clarify-draft">
                    Copyable Clarification Message
                  </label>
                  <textarea
                    id="clarify-draft"
                    className="textarea"
                    style={{ minHeight: '130px' }}
                    value={clarificationDraft}
                    onChange={(e) => setClarificationDraft(e.target.value)}
                  />
                </div>
                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    gap: '10px',
                    flexWrap: 'wrap',
                  }}
                >
                  <button type="button" className="btn btn-secondary" onClick={handleCopyDraft}>
                    {copiedDraft ? <Check size={15} /> : <ClipboardCopy size={15} />}
                    {copiedDraft ? 'Copied to clipboard' : 'Copy draft text'}
                  </button>
                  <button type="submit" className="btn btn-primary" disabled={submittingAction}>
                    <MessageSquare size={15} />
                    {submittingAction ? 'Saving...' : 'Save Clarification Request'}
                  </button>
                </div>
              </form>
            )}

            {/* 4. Hold / Reopen */}
            {activeActionTab === 'hold' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                <div className="field">
                  <label className="field-label" htmlFor="hold-reason">
                    Reason / Reviewer Note
                  </label>
                  <textarea
                    id="hold-reason"
                    className="textarea"
                    value={actionReason}
                    onChange={(e) => setActionReason(e.target.value)}
                    placeholder="Record why this case is placed on hold or reopened..."
                  />
                </div>
                <div style={{ display: 'flex', gap: '10px', justifyContent: 'flex-end', flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    disabled={submittingAction}
                    onClick={() => void handleCaseAction('REOPEN')}
                  >
                    <RotateCcw size={14} />
                    Reopen Case
                  </button>
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={submittingAction}
                    onClick={() => void handleCaseAction('HOLD')}
                  >
                    <PauseCircle size={14} />
                    Place On Hold
                  </button>
                </div>
              </div>
            )}

            {/* 5. Assign Reviewer */}
            {activeActionTab === 'assign' && (
              <form
                onSubmit={(e) => void handleCaseAction('ASSIGN', e)}
                style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
              >
                <div className="field">
                  <label className="field-label" htmlFor="assign-member">
                    Assign To Workspace Member
                  </label>
                  <select
                    id="assign-member"
                    className="select"
                    value={assigneeId}
                    onChange={(e) => setAssigneeId(e.target.value)}
                  >
                    <option value="">Unassigned</option>
                    {(settingsQuery.data?.members ?? []).map((m) => (
                      <option key={m.user_id} value={m.user_id}>
                        {m.full_name} ({m.role})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="assign-note">
                    Handoff Note (optional)
                  </label>
                  <input
                    id="assign-note"
                    className="input"
                    value={actionReason}
                    onChange={(e) => setActionReason(e.target.value)}
                    placeholder="Please check warehouse GRN register for balance 20 units."
                  />
                </div>
                <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                  <button type="submit" className="btn btn-primary" disabled={submittingAction}>
                    <UserCheck size={14} />
                    {submittingAction ? 'Assigning...' : 'Update Assignee'}
                  </button>
                </div>
              </form>
            )}
          </section>

          {/* Timestamped Decision & Audit Timeline */}
          <section className="card card-padded">
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '12px' }}>
              <History size={16} color="var(--accent-indigo)" />
              <h2 style={{ fontSize: '15px', fontWeight: 700 }}>
                Decision & Audit Timeline (IST)
              </h2>
            </div>

            {caseData.decisions.length === 0 && caseData.audit_trail.length === 0 ? (
              <p style={{ fontSize: '13px', color: 'var(--ink-secondary)' }}>
                No manual decisions recorded yet. Latest match run ID:{' '}
                <span className="mono">{caseData.latest_match_run_id}</span>
              </p>
            ) : (
              <ol
                style={{
                  listStyle: 'none',
                  margin: 0,
                  padding: 0,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '10px',
                }}
              >
                {caseData.decisions.map((dec) => (
                  <li
                    key={dec.id}
                    style={{
                      padding: '10px 12px',
                      borderRadius: 'var(--radius-sm)',
                      border: '1px solid var(--border-slate)',
                      background: 'var(--bg-surface-muted)',
                    }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        gap: '8px',
                        flexWrap: 'wrap',
                        fontSize: '12.5px',
                      }}
                    >
                      <div>
                        <strong>{dec.actor_label}</strong> ·{' '}
                        <span className="badge badge-indigo">{dec.action}</span>{' '}
                        {dec.previous_status ? (
                          <span>
                            {dec.previous_status} → <strong>{dec.new_status}</strong>
                          </span>
                        ) : (
                          <strong>{dec.new_status}</strong>
                        )}
                      </div>
                      <span style={{ color: 'var(--ink-secondary)' }}>
                        {formatIstDateTime(dec.created_at)}
                      </span>
                    </div>
                    {dec.reason && (
                      <div style={{ marginTop: '4px', fontSize: '13px' }}>{dec.reason}</div>
                    )}
                    {dec.match_run_id && (
                      <div
                        className="mono"
                        style={{ marginTop: '4px', fontSize: '11px', color: 'var(--ink-secondary)' }}
                      >
                        Match Run: {dec.match_run_id}
                      </div>
                    )}
                  </li>
                ))}

                {caseData.audit_trail.map((ev, idx) => (
                  <li
                    key={ev.id ?? `audit-${idx}`}
                    style={{
                      padding: '10px 12px',
                      borderRadius: 'var(--radius-sm)',
                      border: '1px solid var(--border-slate)',
                      fontSize: '12.5px',
                    }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        gap: '8px',
                        flexWrap: 'wrap',
                      }}
                    >
                      <div>
                        <strong>{ev.actor_label || 'System'}</strong> ·{' '}
                        <span className="badge badge-neutral">
                          {ev.event_type || ev.entity_type || 'AUDIT'}
                        </span>
                      </div>
                      <span style={{ color: 'var(--ink-secondary)' }}>
                        {formatIstDateTime(ev.created_at)}
                      </span>
                    </div>
                    {ev.reason && <div style={{ marginTop: '4px' }}>{ev.reason}</div>}
                  </li>
                ))}
              </ol>
            )}
          </section>
        </div>

        {/* RIGHT: Sticky Source Evidence Viewer */}
        <div
          className={`case-evidence-sticky ${mobilePane === 'review' ? 'case-mobile-hidden' : ''}`}
        >
          <EvidenceViewer
            sourceFiles={caseData.source_files}
            activeFileId={activeFileId}
            onSelectFile={(id) => {
              setActiveFileId(id);
              setActivePointer(null);
            }}
            activePointer={activePointer}
          />
        </div>
      </div>

      {/* Mobile Sticky Action Bar (360-768px) */}
      <div className="mobile-action-dock no-print">
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          style={{ flex: 1 }}
          disabled={submittingAction}
          onClick={handleRerunMatch}
        >
          <RefreshCw size={14} />
          Rerun
        </button>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          style={{ flex: 1 }}
          onClick={() => {
            setMobilePane('review');
            setActiveActionTab('receipt');
            actionsSectionRef.current?.scrollIntoView({ behavior: 'smooth' });
          }}
        >
          <PackagePlus size={14} />
          + Receipt
        </button>
        <button
          type="button"
          className="btn btn-primary btn-sm"
          style={{ flex: 1 }}
          onClick={() => {
            setMobilePane('review');
            setActiveActionTab('resolve');
            actionsSectionRef.current?.scrollIntoView({ behavior: 'smooth' });
          }}
        >
          <ShieldCheck size={14} />
          Resolve
        </button>
      </div>

      {editingSourceFile && (
        <ExtractionEditorModal
          file={editingSourceFile}
          onClose={() => setEditingSourceFile(null)}
          onSaved={async () => {
            setEditingSourceFile(null);
            await handleRerunMatch();
          }}
        />
      )}
    </div>
  );
}
