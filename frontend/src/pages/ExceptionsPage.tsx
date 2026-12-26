import { useMemo } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowDownUp,
  ChevronLeft,
  ChevronRight,
  FilePlus2,
  FilterX,
  Search,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api } from '../lib/api';
import {
  formatCurrency,
  formatIstDate,
  formatIstDateTime,
  parseDecimal,
} from '../lib/format';
import {
  CaseStatusBadge,
  ReasonBadge,
  SeverityBadge,
  UnknownExposureBadge,
} from '../components/StatusBadges';
import { EmptyPanel, ErrorPanel, LoadingPanel } from '../components/UiStates';

const STATUS_OPTIONS = [
  'NEEDS_REVIEW',
  'IN_REVIEW',
  'ON_HOLD',
  'STALE',
  'MATCHED',
  'RESOLVED_OVERRIDE',
  'DUPLICATE',
];

const SEVERITY_OPTIONS = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW', 'NONE'];

const REASON_OPTIONS = [
  'PARTIAL_DELIVERY',
  'MISSING_RECEIPT',
  'PRICE_MISMATCH',
  'TAX_MISMATCH',
  'TOTAL_MISMATCH',
  'UNIT_AMBIGUITY',
  'OVER_BILLED_CAPACITY',
  'CONFIRMED_DUPLICATE',
  'POSSIBLE_DUPLICATE',
  'WEAK_OCR',
  'MISSING_PO',
  'AMBIGUOUS_PO',
  'CURRENCY_MISMATCH',
  'UNSUPPORTED_DOC_TYPE',
];

export function ExceptionsPage() {
  const { mode, activeOrganization, openAuthModal, enterSampleMode } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();

  const filters = useMemo(
    () => ({
      q: searchParams.get('q') ?? '',
      reason: searchParams.get('reason') ?? '',
      status: searchParams.get('status') ?? '',
      severity: searchParams.get('severity') ?? '',
      batch_id: searchParams.get('batch_id') ?? '',
      date_from: searchParams.get('date_from') ?? '',
      date_to: searchParams.get('date_to') ?? '',
      min_amount: searchParams.get('min_amount') ?? '',
      max_amount: searchParams.get('max_amount') ?? '',
      assigned_to: searchParams.get('assigned_to') ?? '',
      sort_by: searchParams.get('sort_by') ?? 'known_exposure_amount',
      sort_dir: (searchParams.get('sort_dir') === 'asc' ? 'asc' : 'desc') as 'asc' | 'desc',
      page: Math.max(1, Number(searchParams.get('page') ?? '1') || 1),
      page_size: 20,
    }),
    [searchParams],
  );

  const updateParam = (key: string, value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value.trim() === '') {
      next.delete(key);
    } else {
      next.set(key, value);
    }
    if (key !== 'page') {
      next.set('page', '1');
    }
    setSearchParams(next, { replace: true });
  };

  const clearAllFilters = () => {
    setSearchParams(new URLSearchParams(), { replace: true });
  };

  const toggleSort = (col: string) => {
    const next = new URLSearchParams(searchParams);
    const nextDir =
      filters.sort_by === col && filters.sort_dir === 'desc' ? 'asc' : 'desc';
    next.set('sort_by', col);
    next.set('sort_dir', nextDir);
    next.set('page', '1');
    setSearchParams(next, { replace: true });
  };

  const batchesQuery = useQuery({
    queryKey: ['batches', mode, activeOrganization?.id],
    queryFn: () => api.listBatches(),
    enabled: mode !== 'anonymous',
  });

  const settingsQuery = useQuery({
    queryKey: ['settings', mode, activeOrganization?.id],
    queryFn: () => api.getSettings(),
    enabled: mode !== 'anonymous',
  });

  const casesQuery = useQuery({
    queryKey: ['cases', mode, activeOrganization?.id, filters],
    queryFn: () => api.listCases(filters),
    enabled: mode !== 'anonymous',
  });

  if (mode === 'anonymous') {
    return (
      <EmptyPanel
        title="Open a workspace to inspect invoice exceptions"
        description="Sign in to view your private reconciliation queue or launch the isolated sample batch with PO-1042 ready for review."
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

  const items = casesQuery.data?.items ?? [];
  const total = casesQuery.data?.total ?? items.length;
  const totalPages = Math.max(1, Math.ceil(total / filters.page_size));
  const currentSearch = searchParams.toString();
  const caseUrlSuffix = currentSearch ? `?${currentSearch}` : '';

  const hasActiveFilters = Boolean(
    filters.q ||
      filters.reason ||
      filters.status ||
      filters.severity ||
      filters.batch_id ||
      filters.date_from ||
      filters.date_to ||
      filters.min_amount ||
      filters.max_amount ||
      filters.assigned_to,
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
      <div className="page-header" style={{ marginBottom: 0 }}>
        <div>
          <h1 className="page-title">Exception Queue</h1>
          <p className="page-subtitle">
            Review mismatched quantities, rates, taxes, and missing receipts. Filters stay in the
            URL as you inspect cases.
          </p>
        </div>
        <Link to="/reconciliations/new" className="btn btn-primary">
          <FilePlus2 size={16} />
          New reconciliation
        </Link>
      </div>

      {/* Filter Toolbar */}
      <section className="card card-padded" aria-label="Search and filter exceptions">
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))',
            gap: '10px',
          }}
        >
          <div className="field exc-search-field">
            <label className="field-label" htmlFor="exc-search">
              Search Invoice, Supplier, PO, or SKU
            </label>
            <div style={{ position: 'relative' }}>
              <Search
                size={15}
                style={{
                  position: 'absolute',
                  left: '11px',
                  top: '50%',
                  transform: 'translateY(-50%)',
                  color: 'var(--ink-secondary)',
                }}
              />
              <input
                id="exc-search"
                className="input"
                style={{ paddingLeft: '34px' }}
                value={filters.q}
                onChange={(e) => updateParam('q', e.target.value)}
                placeholder="e.g., PO-1042, MFC/25-26/042, BRASS-VALVE"
              />
            </div>
          </div>

          <div className="field">
            <label className="field-label" htmlFor="exc-status">
              Status
            </label>
            <select
              id="exc-status"
              className="select"
              value={filters.status}
              onChange={(e) => updateParam('status', e.target.value)}
            >
              <option value="">All statuses</option>
              {STATUS_OPTIONS.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label className="field-label" htmlFor="exc-reason">
              Discrepancy Reason
            </label>
            <select
              id="exc-reason"
              className="select"
              value={filters.reason}
              onChange={(e) => updateParam('reason', e.target.value)}
            >
              <option value="">All reasons</option>
              {REASON_OPTIONS.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label className="field-label" htmlFor="exc-severity">
              Severity
            </label>
            <select
              id="exc-severity"
              className="select"
              value={filters.severity}
              onChange={(e) => updateParam('severity', e.target.value)}
            >
              <option value="">All severities</option>
              {SEVERITY_OPTIONS.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label className="field-label" htmlFor="exc-batch">
              Batch
            </label>
            <select
              id="exc-batch"
              className="select"
              value={filters.batch_id}
              onChange={(e) => updateParam('batch_id', e.target.value)}
            >
              <option value="">All batches</option>
              {(batchesQuery.data ?? []).map((b) => (
                <option key={b.id} value={b.id}>
                  {b.title}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label className="field-label" htmlFor="exc-assignee">
              Assignee
            </label>
            <select
              id="exc-assignee"
              className="select"
              value={filters.assigned_to}
              onChange={(e) => updateParam('assigned_to', e.target.value)}
            >
              <option value="">Anyone</option>
              <option value="unassigned">Unassigned</option>
              {(settingsQuery.data?.members ?? []).map((m) => (
                <option key={m.user_id} value={m.user_id}>
                  {m.full_name}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label className="field-label" htmlFor="exc-date-from">
              Date From
            </label>
            <input
              id="exc-date-from"
              type="date"
              className="input"
              value={filters.date_from}
              onChange={(e) => updateParam('date_from', e.target.value)}
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="exc-date-to">
              Date To
            </label>
            <input
              id="exc-date-to"
              type="date"
              className="input"
              value={filters.date_to}
              onChange={(e) => updateParam('date_to', e.target.value)}
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="exc-min-amt">
              Min Exposure (₹)
            </label>
            <input
              id="exc-min-amt"
              type="number"
              className="input tabular-nums"
              value={filters.min_amount}
              onChange={(e) => updateParam('min_amount', e.target.value)}
              placeholder="0"
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="exc-max-amt">
              Max Exposure (₹)
            </label>
            <input
              id="exc-max-amt"
              type="number"
              className="input tabular-nums"
              value={filters.max_amount}
              onChange={(e) => updateParam('max_amount', e.target.value)}
              placeholder="Any"
            />
          </div>
        </div>

        <div
          style={{
            marginTop: '12px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '10px',
            flexWrap: 'wrap',
            fontSize: '12.5px',
            color: 'var(--ink-secondary)',
          }}
        >
          <span>
            Showing <strong className="tabular-nums">{items.length}</strong> of{' '}
            <strong className="tabular-nums">{total}</strong> cases · Strict{' '}
            <span className="badge badge-success">Matched</span> vs{' '}
            <span className="badge badge-override">Human Override</span> visually separated
          </span>
          {hasActiveFilters && (
            <button type="button" className="btn btn-secondary btn-sm" onClick={clearAllFilters}>
              <FilterX size={14} />
              Reset filters
            </button>
          )}
        </div>
      </section>

      {casesQuery.isLoading && <LoadingPanel label="Fetching exception queue..." />}
      {casesQuery.error && (
        <ErrorPanel
          message={(casesQuery.error as Error).message}
          onRetry={() => casesQuery.refetch()}
        />
      )}

      {!casesQuery.isLoading && !casesQuery.error && items.length === 0 && (
        <EmptyPanel
          title={hasActiveFilters ? 'No cases match your filters' : 'No reconciled invoices yet'}
          description={
            hasActiveFilters
              ? 'Try clearing or broadening your search query, status, or amount filters.'
              : 'Upload a batch of supplier invoices, POs, and GRNs to begin three-way reconciliation.'
          }
          actions={
            hasActiveFilters ? (
              <button type="button" className="btn btn-secondary" onClick={clearAllFilters}>
                Clear all filters
              </button>
            ) : (
              <Link to="/reconciliations/new" className="btn btn-primary">
                Upload & reconcile files
              </Link>
            )
          }
        />
      )}

      {items.length > 0 && (
        <section className="card" style={{ overflow: 'hidden' }}>
          {/* Desktop Table */}
          <div className="table-wrap desktop-only">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Invoice</th>
                  <th>Supplier</th>
                  <th>PO</th>
                  <th>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ padding: 0, minHeight: 'auto', fontWeight: 700 }}
                      onClick={() => toggleSort('doc_date')}
                    >
                      Date <ArrowDownUp size={12} />
                    </button>
                  </th>
                  <th>Status</th>
                  <th>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ padding: 0, minHeight: 'auto', fontWeight: 700 }}
                      onClick={() => toggleSort('severity')}
                    >
                      Severity <ArrowDownUp size={12} />
                    </button>
                  </th>
                  <th>Reason & Summary</th>
                  <th className="num">
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ padding: 0, minHeight: 'auto', fontWeight: 700 }}
                      onClick={() => toggleSort('billed_amount')}
                    >
                      Billed <ArrowDownUp size={12} />
                    </button>
                  </th>
                  <th className="num">
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ padding: 0, minHeight: 'auto', fontWeight: 700 }}
                      onClick={() => toggleSort('known_exposure_amount')}
                    >
                      Known Exposure <ArrowDownUp size={12} />
                    </button>
                  </th>
                  <th>Assignee</th>
                  <th>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ padding: 0, minHeight: 'auto', fontWeight: 700 }}
                      onClick={() => toggleSort('updated_at')}
                    >
                      Updated <ArrowDownUp size={12} />
                    </button>
                  </th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr
                    key={item.id}
                    onClick={() => navigate(`/exceptions/${item.id}${caseUrlSuffix}`)}
                    style={{ cursor: 'pointer' }}
                  >
                    <td>
                      <Link
                        to={`/exceptions/${item.id}${caseUrlSuffix}`}
                        onClick={(e) => e.stopPropagation()}
                        style={{ fontWeight: 600, color: 'var(--accent-indigo)' }}
                      >
                        {item.invoice_number}
                      </Link>
                    </td>
                    <td style={{ maxWidth: '190px' }}>
                      <div className="truncate" title={item.supplier_name}>
                        {item.supplier_name}
                      </div>
                    </td>
                    <td className="mono">{item.po_number || '—'}</td>
                    <td style={{ whiteSpace: 'nowrap', fontSize: '12.5px' }}>
                      {formatIstDate(item.doc_date)}
                    </td>
                    <td>
                      <CaseStatusBadge status={item.status} isStale={item.is_stale} />
                    </td>
                    <td>
                      <SeverityBadge severity={item.severity} />
                    </td>
                    <td style={{ maxWidth: '280px' }}>
                      <div style={{ display: 'flex', gap: '4px', flexWrap: 'wrap', marginBottom: '3px' }}>
                        <ReasonBadge reason={item.primary_reason_code} />
                        {item.exposure_unknown && <UnknownExposureBadge />}
                      </div>
                      <div
                        className="truncate"
                        style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}
                        title={item.summary_explanation}
                      >
                        {item.summary_explanation}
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
                    <td style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
                      {item.assigned_to_name || 'Unassigned'}
                    </td>
                    <td style={{ fontSize: '12px', color: 'var(--ink-secondary)', whiteSpace: 'nowrap' }}>
                      {formatIstDateTime(item.updated_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* Mobile Issue Cards (360-768px) */}
          <div className="mobile-cards">
            {items.map((item) => (
              <Link
                key={item.id}
                to={`/exceptions/${item.id}${caseUrlSuffix}`}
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
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: '8px',
                  }}
                >
                  <span
                    className="truncate"
                    style={{ fontWeight: 700, color: 'var(--accent-indigo)' }}
                  >
                    {item.invoice_number}
                  </span>
                  <CaseStatusBadge status={item.status} isStale={item.is_stale} />
                </div>

                <div className="truncate" style={{ fontWeight: 600 }}>
                  {item.supplier_name}
                </div>

                <div style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
                  {item.summary_explanation}
                </div>

                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: '8px',
                    paddingTop: '6px',
                    borderTop: '1px solid var(--border-slate)',
                  }}
                >
                  <div style={{ display: 'flex', gap: '4px', flexWrap: 'wrap' }}>
                    <ReasonBadge reason={item.primary_reason_code} />
                    {item.exposure_unknown && <UnknownExposureBadge />}
                  </div>
                  <div className="tabular-nums" style={{ textAlign: 'right', flexShrink: 0 }}>
                    <div style={{ fontSize: '11px', color: 'var(--ink-secondary)' }}>Exposure</div>
                    <div
                      style={{
                        fontWeight: 700,
                        color:
                          (parseDecimal(item.known_exposure_amount) ?? 0) > 0
                            ? 'var(--status-critical)'
                            : 'var(--ink-primary)',
                      }}
                    >
                      {formatCurrency(item.known_exposure_amount, item.currency)}
                    </div>
                  </div>
                </div>
              </Link>
            ))}
          </div>

          {/* Pagination */}
          {totalPages > 1 && (
            <div
              style={{
                padding: '12px 16px',
                borderTop: '1px solid var(--border-slate)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
              }}
            >
              <span style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
                Page <strong className="tabular-nums">{filters.page}</strong> of{' '}
                <strong className="tabular-nums">{totalPages}</strong>
              </span>
              <div style={{ display: 'flex', gap: '8px' }}>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={filters.page <= 1}
                  onClick={() => updateParam('page', String(filters.page - 1))}
                >
                  <ChevronLeft size={14} />
                  Previous
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={filters.page >= totalPages}
                  onClick={() => updateParam('page', String(filters.page + 1))}
                >
                  Next
                  <ChevronRight size={14} />
                </button>
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
