import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Download, Printer, ShieldCheck } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api, ApiError } from '../lib/api';
import { formatCurrency } from '../lib/format';
import { CaseStatusBadge, ReasonBadge } from '../components/StatusBadges';
import { EmptyPanel, ErrorPanel, LoadingPanel } from '../components/UiStates';

export function ReportsPage() {
  const { mode, activeOrganization, openAuthModal, enterSampleMode } = useAuth();

  const [batchId, setBatchId] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [reasonFilter, setReasonFilter] = useState('');
  const [searchText, setSearchText] = useState('');
  const [downloadingCsv, setDownloadingCsv] = useState(false);
  const [csvError, setCsvError] = useState<string | null>(null);

  const batchesQuery = useQuery({
    queryKey: ['batches', mode, activeOrganization?.id],
    queryFn: () => api.listBatches(),
    enabled: mode !== 'anonymous',
  });

  const summaryQuery = useQuery({
    queryKey: [
      'report-summary',
      mode,
      activeOrganization?.id,
      batchId,
      statusFilter,
      reasonFilter,
      searchText,
    ],
    queryFn: () =>
      api.getReportSummary({
        batch_id: batchId || undefined,
        status: statusFilter || undefined,
        reason: reasonFilter || undefined,
        q: searchText.trim() || undefined,
      }),
    enabled: mode !== 'anonymous',
  });

  if (mode === 'anonymous') {
    return (
      <EmptyPanel
        title="Sign in or launch sample mode to export reconciliation reports"
        description="Download formula-safe CSV exception exports or print a clean audit-ready PDF summary."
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

  const handleDownloadCsv = async () => {
    setCsvError(null);
    setDownloadingCsv(true);
    try {
      await api.downloadCsvReport({
        batch_id: batchId || undefined,
        status: statusFilter || undefined,
        reason: reasonFilter || undefined,
        q: searchText.trim() || undefined,
      });
    } catch (err) {
      setCsvError(
        err instanceof ApiError ? err.message : 'Unable to export CSV report.',
      );
    } finally {
      setDownloadingCsv(false);
    }
  };

  const summary = summaryQuery.data;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
      <div className="page-header no-print" style={{ marginBottom: 0 }}>
        <div>
          <h1 className="page-title">Reports & Audit Exports</h1>
          <p className="page-subtitle">
            Export formula-injection-neutralised CSV files or print a clean PDF summary of
            invoices in scope.
          </p>
        </div>
        <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={downloadingCsv}
            onClick={handleDownloadCsv}
          >
            <Download size={15} />
            {downloadingCsv ? 'Exporting CSV...' : 'Download CSV Export'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => window.print()}
          >
            <Printer size={15} />
            Print / Save PDF Summary
          </button>
        </div>
      </div>

      {/* Filters (hidden in print) */}
      <section className="card card-padded no-print">
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))',
            gap: '10px',
          }}
        >
          <div className="field">
            <label className="field-label" htmlFor="rep-search">
              Search Invoice / Supplier / PO
            </label>
            <input
              id="rep-search"
              className="input"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="e.g., PO-1042"
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="rep-batch">
              Batch
            </label>
            <select
              id="rep-batch"
              className="select"
              value={batchId}
              onChange={(e) => setBatchId(e.target.value)}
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
            <label className="field-label" htmlFor="rep-status">
              Status
            </label>
            <select
              id="rep-status"
              className="select"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
            >
              <option value="">All statuses</option>
              <option value="NEEDS_REVIEW">NEEDS_REVIEW</option>
              <option value="IN_REVIEW">IN_REVIEW</option>
              <option value="ON_HOLD">ON_HOLD</option>
              <option value="MATCHED">MATCHED</option>
              <option value="RESOLVED_OVERRIDE">RESOLVED_OVERRIDE</option>
            </select>
          </div>
          <div className="field">
            <label className="field-label" htmlFor="rep-reason">
              Reason
            </label>
            <select
              id="rep-reason"
              className="select"
              value={reasonFilter}
              onChange={(e) => setReasonFilter(e.target.value)}
            >
              <option value="">All reasons</option>
              <option value="PARTIAL_DELIVERY">PARTIAL_DELIVERY</option>
              <option value="MISSING_RECEIPT">MISSING_RECEIPT</option>
              <option value="PRICE_MISMATCH">PRICE_MISMATCH</option>
              <option value="TOTAL_MISMATCH">TOTAL_MISMATCH</option>
              <option value="UNIT_AMBIGUITY">UNIT_AMBIGUITY</option>
              <option value="WEAK_OCR">WEAK_OCR</option>
            </select>
          </div>
        </div>
        <div
          style={{
            marginTop: '10px',
            display: 'flex',
            alignItems: 'center',
            gap: '6px',
            fontSize: '12px',
            color: 'var(--ink-secondary)',
          }}
        >
          <ShieldCheck size={14} color="var(--status-success)" />
          <span>
            CSV exports neutralize leading formula prefixes (<code>=</code>, <code>+</code>,{' '}
            <code>-</code>, <code>@</code>) automatically for spreadsheet safety.
          </span>
        </div>
      </section>

      {csvError && (
        <div className="banner banner-critical no-print" role="alert">
          <span>{csvError}</span>
        </div>
      )}

      {summaryQuery.isLoading && <LoadingPanel label="Generating reconciliation summary..." />}
      {summaryQuery.error && (
        <ErrorPanel
          message={(summaryQuery.error as Error).message}
          onRetry={() => summaryQuery.refetch()}
        />
      )}

      {summary && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
          {/* Printable Summary Header */}
          <section className="card card-padded">
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'flex-start',
                gap: '12px',
                flexWrap: 'wrap',
              }}
            >
              <div>
                <h2 style={{ fontSize: '18px', fontWeight: 700 }}>
                  InvoiceAI — Exception Summary Report
                </h2>
                <p style={{ fontSize: '13px', color: 'var(--ink-secondary)', marginTop: '2px' }}>
                  Workspace: <strong>{summary.workspace_name}</strong> · Currency:{' '}
                  <strong>{summary.currency}</strong>
                </p>
              </div>
              <div style={{ textAlign: 'right', fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
                <div>Generated: {summary.generated_at_ist}</div>
                <div>
                  Scope: Batch={summary.scope.batch_id} · Status={summary.scope.status} · Reason=
                  {summary.scope.reason}
                </div>
              </div>
            </div>

            <div
              style={{
                marginTop: '16px',
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))',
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
                <div style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>
                  Unique Total Billed
                </div>
                <div className="tabular-nums" style={{ fontSize: '20px', fontWeight: 700 }}>
                  {formatCurrency(summary.totals.total_billed, summary.currency)}
                </div>
              </div>
              <div
                style={{
                  padding: '12px',
                  borderRadius: 'var(--radius-sm)',
                  background: 'var(--bg-surface-muted)',
                  border: '1px solid var(--border-slate)',
                }}
              >
                <div style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>
                  Known Amount Under Review
                </div>
                <div
                  className="tabular-nums"
                  style={{ fontSize: '20px', fontWeight: 700, color: 'var(--status-critical)' }}
                >
                  {formatCurrency(summary.totals.known_amount_under_review, summary.currency)}
                </div>
              </div>
              <div
                style={{
                  padding: '12px',
                  borderRadius: 'var(--radius-sm)',
                  background: 'var(--bg-surface-muted)',
                  border: '1px solid var(--border-slate)',
                }}
              >
                <div style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>
                  Favourable Rate Variance
                </div>
                <div
                  className="tabular-nums"
                  style={{ fontSize: '20px', fontWeight: 700, color: 'var(--status-success)' }}
                >
                  {formatCurrency(summary.totals.favourable_variance, summary.currency)}
                </div>
              </div>
              <div
                style={{
                  padding: '12px',
                  borderRadius: 'var(--radius-sm)',
                  background: 'var(--bg-surface-muted)',
                  border: '1px solid var(--border-slate)',
                }}
              >
                <div style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>
                  Cases in Scope
                </div>
                <div className="tabular-nums" style={{ fontSize: '20px', fontWeight: 700 }}>
                  {summary.totals.case_count}
                </div>
              </div>
            </div>
          </section>

          {/* Cases Table */}
          <section className="card" style={{ overflow: 'hidden' }}>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Invoice</th>
                    <th>Supplier</th>
                    <th>PO</th>
                    <th>Status</th>
                    <th>Primary Reason</th>
                    <th className="num">Billed</th>
                    <th className="num">Known Exposure</th>
                    <th>Explanation / Reviewer Notes</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.items.map((item) => (
                    <tr key={item.case_id}>
                      <td style={{ fontWeight: 600 }}>{item.invoice_number}</td>
                      <td>{item.supplier_name}</td>
                      <td className="mono">{item.po_number}</td>
                      <td>
                        <CaseStatusBadge status={item.status} />
                      </td>
                      <td>
                        <ReasonBadge reason={item.primary_reason_code} />
                      </td>
                      <td className="num">
                        {formatCurrency(item.billed_amount, summary.currency)}
                      </td>
                      <td className="num" style={{ fontWeight: 700 }}>
                        {formatCurrency(item.known_exposure_amount, summary.currency)}
                        {item.exposure_unknown && ' (+Unknown)'}
                      </td>
                      <td style={{ fontSize: '12.5px' }}>
                        {item.resolution_reason || item.summary_explanation}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
