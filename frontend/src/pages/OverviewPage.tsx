import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight,
  Download,
  FilePlus2,
  FilterX,
  HelpCircle,
  ShieldCheck,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api } from '../lib/api';
import {
  formatCurrency,
  formatIstDateTime,
  humanizeReasonCode,
  parseDecimal,
} from '../lib/format';
import {
  CaseStatusBadge,
  ReasonBadge,
  SeverityBadge,
  UnknownExposureBadge,
} from '../components/StatusBadges';
import { EmptyPanel, ErrorPanel, LoadingPanel } from '../components/UiStates';

type MetricFilter =
  | { kind: 'all' }
  | { kind: 'needs_review' }
  | { kind: 'matched' }
  | { kind: 'unknown' }
  | { kind: 'reason'; reason: string };

export function OverviewPage() {
  const { mode, activeOrganization, openAuthModal, enterSampleMode } = useAuth();
  const navigate = useNavigate();

  const [selectedBatchId, setSelectedBatchId] = useState<string>('');
  const [selectedPeriod, setSelectedPeriod] = useState<string>('');
  const [activeFilter, setActiveFilter] = useState<MetricFilter>({ kind: 'all' });

  const batchesQuery = useQuery({
    queryKey: ['batches', mode, activeOrganization?.id],
    queryFn: () => api.listBatches(),
    enabled: mode !== 'anonymous',
  });

  const periodOptions = useMemo(() => {
    const set = new Set<string>();
    for (const b of batchesQuery.data ?? []) {
      if (b.period_label) set.add(b.period_label);
    }
    return Array.from(set);
  }, [batchesQuery.data]);

  const overviewQuery = useQuery({
    queryKey: ['overview', mode, activeOrganization?.id, selectedBatchId, selectedPeriod],
    queryFn: () =>
      api.getOverview({
        batch_id: selectedBatchId || undefined,
        period: selectedPeriod || undefined,
      }),
    enabled: mode !== 'anonymous',
  });

  const casesQuery = useQuery({
    queryKey: ['overview-cases', mode, activeOrganization?.id, selectedBatchId, activeFilter],
    queryFn: () =>
      api.listCases({
        batch_id: selectedBatchId || undefined,
        status:
          activeFilter.kind === 'needs_review'
            ? 'NEEDS_REVIEW'
            : activeFilter.kind === 'matched'
              ? 'MATCHED'
              : undefined,
        reason: activeFilter.kind === 'reason' ? activeFilter.reason : undefined,
        sort_by: 'known_exposure_amount',
        sort_dir: 'desc',
        page: 1,
        page_size: 25,
      }),
    enabled: mode !== 'anonymous',
  });

  const templatesQuery = useQuery({
    queryKey: ['templates'],
    queryFn: () => api.getTemplates(),
    enabled: mode !== 'anonymous',
  });

  if (mode === 'anonymous') {
    return (
      <EmptyPanel
        title="Sign in or explore the sample batch"
        description="Private workspaces require authentication. Launch the isolated sample workspace to inspect PO-1042 immediately or sign in to your company workspace."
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

  const metrics = overviewQuery.data;
  const rawItems = casesQuery.data?.items ?? [];
  const filteredItems =
    activeFilter.kind === 'unknown'
      ? rawItems.filter((item) => item.exposure_unknown)
      : rawItems;

  const maxReasonAmount = Math.max(
    1,
    ...(metrics?.reason_breakdown ?? []).map((r) => parseDecimal(r.amount) ?? 0),
  );

  const buildExceptionsLink = () => {
    const sp = new URLSearchParams();
    if (selectedBatchId) sp.set('batch_id', selectedBatchId);
    if (activeFilter.kind === 'needs_review') sp.set('status', 'NEEDS_REVIEW');
    if (activeFilter.kind === 'matched') sp.set('status', 'MATCHED');
    if (activeFilter.kind === 'reason') sp.set('reason', activeFilter.reason);
    const q = sp.toString();
    return `/exceptions${q ? `?${q}` : ''}`;
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
      {/* Page Header */}
      <div className="page-header" style={{ marginBottom: 0 }}>
        <div>
          <h1 className="page-title">{activeOrganization?.name || 'Workspace Overview'}</h1>
          <p className="page-subtitle">
            Deterministic reconciliation summary · Currency{' '}
            <strong>{metrics?.currency || activeOrganization?.base_currency || 'INR'}</strong> ·
            Timestamps in Asia/Kolkata (IST)
          </p>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
          <div style={{ minWidth: '160px' }}>
            <label htmlFor="overview-period" className="sr-only">
              Reporting period
            </label>
            <select
              id="overview-period"
              className="select"
              value={selectedPeriod}
              onChange={(e) => setSelectedPeriod(e.target.value)}
            >
              <option value="">All periods</option>
              {periodOptions.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </div>

          <div style={{ minWidth: '190px' }}>
            <label htmlFor="overview-batch" className="sr-only">
              Batch filter
            </label>
            <select
              id="overview-batch"
              className="select"
              value={selectedBatchId}
              onChange={(e) => setSelectedBatchId(e.target.value)}
            >
              <option value="">All reconciliation batches</option>
              {(batchesQuery.data ?? []).map((b) => (
                <option key={b.id} value={b.id}>
                  {b.title} ({b.period_label})
                </option>
              ))}
            </select>
          </div>

          <Link to="/reconciliations/new" className="btn btn-primary">
            <FilePlus2 size={16} />
            New reconciliation
          </Link>
        </div>
      </div>

      {overviewQuery.isLoading && <LoadingPanel label="Calculating reconciliation metrics..." />}
      {overviewQuery.error && (
        <ErrorPanel
          message={(overviewQuery.error as Error).message}
          onRetry={() => overviewQuery.refetch()}
        />
      )}

      {metrics && (
        <>
          {/* 4 Compact KPI Metrics */}
          <section
            aria-label="Reconciliation summary metrics"
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
              gap: '14px',
            }}
          >
            <button
              type="button"
              className="card card-padded"
              onClick={() => setActiveFilter({ kind: 'all' })}
              style={{
                textAlign: 'left',
                borderColor:
                  activeFilter.kind === 'all'
                    ? 'var(--accent-indigo)'
                    : 'var(--border-slate)',
              }}
            >
              <div style={{ fontSize: '12.5px', fontWeight: 600, color: 'var(--ink-secondary)' }}>
                Unique Invoices Processed
              </div>
              <div
                className="tabular-nums"
                style={{ fontSize: '28px', fontWeight: 700, marginTop: '6px' }}
              >
                {metrics.unique_invoices_processed}
              </div>
              <div style={{ fontSize: '12px', color: 'var(--ink-secondary)', marginTop: '4px' }}>
                Excludes confirmed file & business duplicates
              </div>
            </button>

            <button
              type="button"
              className="card card-padded"
              onClick={() =>
                setActiveFilter((prev) =>
                  prev.kind === 'needs_review' ? { kind: 'all' } : { kind: 'needs_review' },
                )
              }
              style={{
                textAlign: 'left',
                borderColor:
                  activeFilter.kind === 'needs_review'
                    ? 'var(--status-critical)'
                    : 'var(--border-slate)',
              }}
            >
              <div style={{ fontSize: '12.5px', fontWeight: 600, color: 'var(--ink-secondary)' }}>
                Invoices Needing Review
              </div>
              <div
                className="tabular-nums"
                style={{
                  fontSize: '28px',
                  fontWeight: 700,
                  marginTop: '6px',
                  color:
                    metrics.invoices_needing_review > 0
                      ? 'var(--status-critical)'
                      : 'var(--ink-primary)',
                }}
              >
                {metrics.invoices_needing_review}
              </div>
              <div style={{ fontSize: '12px', color: 'var(--ink-secondary)', marginTop: '4px' }}>
                Click to filter unresolved discrepancies
              </div>
            </button>

            <button
              type="button"
              className="card card-padded"
              onClick={() =>
                setActiveFilter((prev) =>
                  prev.kind === 'matched' ? { kind: 'all' } : { kind: 'matched' },
                )
              }
              style={{
                textAlign: 'left',
                borderColor:
                  activeFilter.kind === 'matched'
                    ? 'var(--status-success)'
                    : 'var(--border-slate)',
              }}
            >
              <div style={{ fontSize: '12.5px', fontWeight: 600, color: 'var(--ink-secondary)' }}>
                Confirmed Matched Invoices
              </div>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'baseline',
                  gap: '10px',
                  marginTop: '6px',
                  flexWrap: 'wrap',
                }}
              >
                <span
                  className="tabular-nums"
                  style={{
                    fontSize: '28px',
                    fontWeight: 700,
                    color: 'var(--status-success)',
                  }}
                >
                  {metrics.confirmed_matched_invoices}
                </span>
                <span className="badge badge-override" title="Cleared via explicit human override">
                  <ShieldCheck size={12} aria-hidden="true" />
                  {metrics.human_override_invoices} Human Override
                </span>
              </div>
              <div style={{ fontSize: '12px', color: 'var(--ink-secondary)', marginTop: '4px' }}>
                Strict policy matches kept separate from overrides
              </div>
            </button>

            <button
              type="button"
              className="card card-padded"
              onClick={() =>
                setActiveFilter((prev) =>
                  prev.kind === 'unknown' ? { kind: 'all' } : { kind: 'unknown' },
                )
              }
              style={{
                textAlign: 'left',
                borderColor:
                  activeFilter.kind === 'unknown'
                    ? 'var(--status-warning)'
                    : 'var(--border-slate)',
              }}
            >
              <div style={{ fontSize: '12.5px', fontWeight: 600, color: 'var(--ink-secondary)' }}>
                Known Amount Under Review
              </div>
              <div
                className="tabular-nums"
                style={{ fontSize: '26px', fontWeight: 700, marginTop: '6px' }}
              >
                {formatCurrency(metrics.known_amount_under_review, metrics.currency)}
              </div>
              <div
                style={{
                  fontSize: '12px',
                  color: 'var(--ink-secondary)',
                  marginTop: '4px',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '6px',
                }}
              >
                <HelpCircle size={13} color="var(--status-warning)" />
                <span>
                  <strong className="tabular-nums">{metrics.unknown_exposure_count}</strong> with
                  Unknown Exposure
                </span>
              </div>
            </button>
          </section>

          {metrics.unique_invoices_processed === 0 ? (
            <EmptyPanel
              title="No reconciled invoices in this batch yet"
              description="Upload supplier invoices, purchase orders, and GRN receipts in New Reconciliation, or download the CSV templates below to format your export."
              actions={
                <>
                  <Link to="/reconciliations/new" className="btn btn-primary">
                    <FilePlus2 size={15} />
                    Upload & Reconcile Batch
                  </Link>
                  {(templatesQuery.data?.templates ?? []).map((tpl) => (
                    <button
                      key={tpl.name}
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => api.downloadTemplate(tpl.name)}
                    >
                      <Download size={14} />
                      {tpl.name}
                    </button>
                  ))}
                </>
              }
            />
          ) : (
            <>
              {/* Interactive Exception Breakdown Bar */}
              {metrics.reason_breakdown.length > 0 && (
                <section className="card card-padded" aria-label="Exception breakdown by reason">
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: '10px',
                      marginBottom: '12px',
                      flexWrap: 'wrap',
                    }}
                  >
                    <div>
                      <h2 style={{ fontSize: '15px', fontWeight: 700 }}>
                        Exception Breakdown by Discrepancy Reason
                      </h2>
                      <p style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
                        Click any category bar to filter the actionable cases table below.
                      </p>
                    </div>
                    {activeFilter.kind !== 'all' && (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => setActiveFilter({ kind: 'all' })}
                      >
                        <FilterX size={14} />
                        Clear filter
                      </button>
                    )}
                  </div>

                  <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                    {metrics.reason_breakdown.map((row) => {
                      const amt = parseDecimal(row.amount) ?? 0;
                      const pct = Math.max(6, Math.round((amt / maxReasonAmount) * 100));
                      const isSelected =
                        activeFilter.kind === 'reason' && activeFilter.reason === row.reason;
                      return (
                        <button
                          key={row.reason}
                          type="button"
                          className="reason-bar-row"
                          onClick={() =>
                            setActiveFilter((prev) =>
                              prev.kind === 'reason' && prev.reason === row.reason
                                ? { kind: 'all' }
                                : { kind: 'reason', reason: row.reason },
                            )
                          }
                          style={{
                            width: '100%',
                            textAlign: 'left',
                            padding: '8px 10px',
                            borderRadius: 'var(--radius-sm)',
                            border: `1px solid ${
                              isSelected ? 'var(--accent-indigo)' : 'var(--border-slate)'
                            }`,
                            background: isSelected
                              ? 'var(--accent-indigo-soft)'
                              : 'var(--bg-surface)',
                          }}
                        >
                          <div style={{ fontWeight: 600, fontSize: '13px' }}>
                            {humanizeReasonCode(row.reason)}{' '}
                            <span style={{ color: 'var(--ink-secondary)', fontWeight: 500 }}>
                              ({row.count})
                            </span>
                          </div>
                          <div
                            className="reason-bar-track"
                            style={{
                              height: '10px',
                              borderRadius: '999px',
                              background: 'var(--bg-surface-hover)',
                              overflow: 'hidden',
                            }}
                          >
                            <div
                              style={{
                                width: `${pct}%`,
                                height: '100%',
                                borderRadius: '999px',
                                background: isSelected
                                  ? 'var(--accent-indigo)'
                                  : 'var(--status-critical)',
                              }}
                            />
                          </div>
                          <div
                            className="tabular-nums"
                            style={{ fontWeight: 700, fontSize: '13px', minWidth: '100px', textAlign: 'right' }}
                          >
                            {formatCurrency(row.amount, metrics.currency)}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </section>
              )}

              {/* Actionable Exception Table */}
              <section className="card" style={{ overflow: 'hidden' }}>
                <div
                  style={{
                    padding: '14px 18px',
                    borderBottom: '1px solid var(--border-slate)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: '12px',
                    flexWrap: 'wrap',
                  }}
                >
                  <div>
                    <h2 style={{ fontSize: '15px', fontWeight: 700 }}>
                      Actionable Reconciliation Queue
                    </h2>
                    <p style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
                      Sorted by highest rupee exposure. Select any row to inspect line-by-line
                      evidence.
                    </p>
                  </div>
                  <Link to={buildExceptionsLink()} className="btn btn-secondary btn-sm">
                    Open full exception queue
                    <ArrowRight size={14} />
                  </Link>
                </div>

                {casesQuery.isLoading ? (
                  <div style={{ padding: '16px' }}>
                    <LoadingPanel label="Loading cases..." />
                  </div>
                ) : filteredItems.length === 0 ? (
                  <div style={{ padding: '28px', textAlign: 'center', color: 'var(--ink-secondary)' }}>
                    No invoices match the selected overview filter.
                  </div>
                ) : (
                  <>
                    {/* Desktop Table */}
                    <div className="table-wrap desktop-only">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Invoice</th>
                            <th>Supplier</th>
                            <th>PO Ref</th>
                            <th>Status</th>
                            <th>Severity</th>
                            <th>Primary Reason</th>
                            <th className="num">Billed</th>
                            <th className="num">Known Exposure</th>
                            <th>Updated (IST)</th>
                          </tr>
                        </thead>
                        <tbody>
                          {filteredItems.map((item) => (
                            <tr
                              key={item.id}
                              onClick={() => navigate(`/exceptions/${item.id}`)}
                              style={{ cursor: 'pointer' }}
                            >
                              <td style={{ whiteSpace: 'nowrap' }}>
                                <Link
                                  to={`/exceptions/${item.id}`}
                                  onClick={(e) => e.stopPropagation()}
                                  style={{ fontWeight: 600, color: 'var(--accent-indigo)' }}
                                >
                                  {item.invoice_number}
                                </Link>
                              </td>
                              <td style={{ maxWidth: '170px' }}>
                                <div className="truncate" title={item.supplier_name}>
                                  {item.supplier_name}
                                </div>
                              </td>
                              <td className="mono" style={{ whiteSpace: 'nowrap' }}>
                                {item.po_number || '—'}
                              </td>
                              <td>
                                <CaseStatusBadge status={item.status} isStale={item.is_stale} />
                              </td>
                              <td>
                                <SeverityBadge severity={item.severity} />
                              </td>
                              <td>
                                <div style={{ display: 'flex', gap: '4px', flexWrap: 'wrap' }}>
                                  <ReasonBadge reason={item.primary_reason_code} />
                                  {item.exposure_unknown && <UnknownExposureBadge />}
                                </div>
                              </td>
                              <td className="num">
                                {formatCurrency(item.billed_amount, item.currency)}
                              </td>
                              <td
                                className="num"
                                style={{
                                  fontWeight: 700,
                                  color:
                                    (parseDecimal(item.known_exposure_amount) ?? 0) > 0
                                      ? 'var(--status-critical)'
                                      : 'var(--ink-primary)',
                                }}
                              >
                                {formatCurrency(item.known_exposure_amount, item.currency)}
                              </td>
                              <td style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>
                                {formatIstDateTime(item.updated_at)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    {/* Mobile Cards */}
                    <div className="mobile-cards">
                      {filteredItems.map((item) => (
                        <Link
                          key={item.id}
                          to={`/exceptions/${item.id}`}
                          className="card"
                          style={{
                            padding: '14px',
                            display: 'flex',
                            flexDirection: 'column',
                            gap: '8px',
                          }}
                        >
                          <div
                            style={{
                              display: 'flex',
                              justifyContent: 'space-between',
                              gap: '8px',
                              alignItems: 'center',
                            }}
                          >
                            <span style={{ fontWeight: 700, color: 'var(--accent-indigo)' }}>
                              {item.invoice_number}
                            </span>
                            <CaseStatusBadge status={item.status} isStale={item.is_stale} />
                          </div>
                          <div className="truncate" style={{ fontWeight: 500 }}>
                            {item.supplier_name}
                          </div>
                          <div
                            style={{
                              display: 'flex',
                              justifyContent: 'space-between',
                              fontSize: '12.5px',
                            }}
                          >
                            <span style={{ color: 'var(--ink-secondary)' }}>
                              PO: {item.po_number || '—'}
                            </span>
                            <span
                              className="tabular-nums"
                              style={{ fontWeight: 700, color: 'var(--status-critical)' }}
                            >
                              {formatCurrency(item.known_exposure_amount, item.currency)}
                            </span>
                          </div>
                          <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                            <ReasonBadge reason={item.primary_reason_code} />
                            {item.exposure_unknown && <UnknownExposureBadge />}
                          </div>
                        </Link>
                      ))}
                    </div>
                  </>
                )}
              </section>
            </>
          )}
        </>
      )}
    </div>
  );
}
