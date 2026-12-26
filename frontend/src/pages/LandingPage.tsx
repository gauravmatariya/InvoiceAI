import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight,
  CheckCircle2,
  Download,
  FileSearch,
  Layers,
  Lock,
  PlayCircle,
  Scale,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api, ApiError } from '../lib/api';
import { formatBytes } from '../lib/format';
import { BrandMark } from '../components/BrandMark';

export function LandingPage() {
  const {
    mode,
    activeOrganization,
    openAuthModal,
    enterSampleMode,
  } = useAuth();
  const navigate = useNavigate();
  const [startingSample, setStartingSample] = useState(false);
  const [sampleError, setSampleError] = useState<string | null>(null);
  const [downloadingFile, setDownloadingFile] = useState<string | null>(null);

  const templatesQuery = useQuery({
    queryKey: ['public-templates'],
    queryFn: () => api.getTemplates(),
    retry: 1,
  });

  const handleStartReconciliation = () => {
    if (mode === 'authenticated') {
      navigate('/reconciliations/new');
    } else {
      openAuthModal('register');
    }
  };

  const handleExploreSample = async () => {
    setSampleError(null);
    setStartingSample(true);
    try {
      await enterSampleMode();
      navigate('/exceptions');
    } catch (err) {
      setSampleError(
        err instanceof ApiError
          ? err.message
          : 'Unable to start sample session right now. Please try again.',
      );
    } finally {
      setStartingSample(false);
    }
  };

  const handleDownload = async (name: string) => {
    setDownloadingFile(name);
    try {
      await api.downloadTemplate(name);
    } finally {
      setDownloadingFile(null);
    }
  };

  return (
    <div style={{ minHeight: '100vh', background: 'var(--bg-canvas)' }}>
      {/* Clean top navigation */}
      <header
        style={{
          background: 'var(--bg-surface)',
          borderBottom: '1px solid var(--border-slate)',
          padding: '12px 24px',
        }}
      >
        <div
          style={{
            maxWidth: '1200px',
            margin: '0 auto',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '12px',
            flexWrap: 'wrap',
          }}
        >
          <BrandMark />
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
            {mode !== 'anonymous' && activeOrganization ? (
              <Link to="/overview" className="btn btn-secondary btn-sm">
                Open {mode === 'sample' ? 'Sample Desk' : activeOrganization.name}
                <ArrowRight size={14} />
              </Link>
            ) : (
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => openAuthModal('signin')}
              >
                Sign in
              </button>
            )}
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={handleStartReconciliation}
            >
              Start reconciliation
            </button>
          </div>
        </div>
      </header>

      <main
        style={{
          maxWidth: '1200px',
          margin: '0 auto',
          padding: '40px 24px 64px',
          display: 'flex',
          flexDirection: 'column',
          gap: '32px',
        }}
      >
        {/* Hero */}
        <section className="card hero-card">
          <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
            <div
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px',
                fontSize: '12px',
                fontWeight: 600,
                color: 'var(--accent-indigo)',
                background: 'var(--accent-indigo-soft)',
                border: '1px solid var(--accent-indigo-border)',
                padding: '4px 10px',
                borderRadius: 'var(--radius-pill)',
                alignSelf: 'flex-start',
              }}
            >
              <Lock size={12} aria-hidden="true" />
              <span>Deterministic Three-Way AP Reconciliation · INR & IST Ready</span>
            </div>

            <h1
              style={{
                fontSize: 'clamp(28px, 4vw, 38px)',
                fontWeight: 700,
                lineHeight: 1.15,
                letterSpacing: '-0.025em',
                color: 'var(--ink-primary)',
              }}
            >
              Catch invoice errors before payment.
            </h1>

            <p
              style={{
                fontSize: '16px',
                lineHeight: 1.6,
                color: 'var(--ink-secondary)',
                maxWidth: '580px',
              }}
            >
              Match supplier invoices against purchase orders and goods receipts. Review
              discrepancies with the original evidence beside every decision.
            </p>

            {sampleError && (
              <div className="banner banner-critical" role="alert">
                <span>{sampleError}</span>
              </div>
            )}

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '12px', marginTop: '4px' }}>
              <button
                type="button"
                className="btn btn-primary btn-lg"
                onClick={handleStartReconciliation}
              >
                Start reconciliation
                <ArrowRight size={16} />
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-lg"
                onClick={handleExploreSample}
                disabled={startingSample}
              >
                <PlayCircle size={16} />
                {startingSample ? 'Preparing sample batch...' : 'Explore a sample batch'}
              </button>
            </div>

            <p style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
              Sample sessions run in an isolated, resettable sandbox and never mix with private
              company workspaces. Private workspaces require authentication.
            </p>
          </div>

          {/* Concrete PO-1042 Exception Preview Card */}
          <div
            style={{
              background: 'var(--bg-surface-muted)',
              border: '1px solid var(--border-slate)',
              borderRadius: 'var(--radius-lg)',
              padding: '20px',
              display: 'flex',
              flexDirection: 'column',
              gap: '14px',
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: '8px',
                flexWrap: 'wrap',
              }}
            >
              <span style={{ fontWeight: 700, fontSize: '13.5px' }}>
                Sample Discrepancy Preview · PO-1042
              </span>
              <span className="badge badge-critical">Needs Review</span>
            </div>

            <div
              style={{
                background: 'var(--bg-surface)',
                border: '1px solid var(--border-slate)',
                borderRadius: 'var(--radius-md)',
                padding: '14px',
                display: 'flex',
                flexDirection: 'column',
                gap: '8px',
              }}
            >
              <div style={{ fontSize: '13px', fontWeight: 600 }}>
                MFC/25-26/042 · Mehta Flow Control Systems Pvt Ltd
              </div>
              <p style={{ fontSize: '13px', color: 'var(--ink-secondary)' }}>
                100 units billed. 80 accepted against PO-1042. Review the remaining 20 units at{' '}
                <strong className="tabular-nums">₹500.00</strong> each.
              </p>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
                  gap: '8px',
                  paddingTop: '8px',
                  borderTop: '1px solid var(--border-slate)',
                  fontSize: '12px',
                }}
              >
                <div>
                  <div style={{ color: 'var(--ink-secondary)' }}>Ordered / Accepted</div>
                  <div className="tabular-nums" style={{ fontWeight: 600 }}>
                    100 / 80 PCS
                  </div>
                </div>
                <div>
                  <div style={{ color: 'var(--ink-secondary)' }}>Billed Qty</div>
                  <div className="tabular-nums" style={{ fontWeight: 600 }}>
                    100 PCS
                  </div>
                </div>
                <div>
                  <div style={{ color: 'var(--ink-secondary)' }}>Known Exposure</div>
                  <div
                    className="tabular-nums"
                    style={{ fontWeight: 700, color: 'var(--status-critical)' }}
                  >
                    ₹10,000.00
                  </div>
                </div>
              </div>
            </div>

            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
                gap: '8px',
                fontSize: '12px',
                color: 'var(--ink-secondary)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                <Layers size={14} color="var(--accent-indigo)" />
                <span>3-way PO & GRN</span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                <FileSearch size={14} color="var(--accent-indigo)" />
                <span>Bbox Evidence</span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                <CheckCircle2 size={14} color="var(--status-success)" />
                <span>Full Audit Trail</span>
              </div>
            </div>
          </div>
        </section>

        {/* Strict Tolerance & Rounding Policy Explainer */}
        <section className="card card-padded">
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '10px',
              marginBottom: '12px',
            }}
          >
            <Scale size={18} color="var(--accent-indigo)" />
            <h2 style={{ fontSize: '16px', fontWeight: 700 }}>
              Strict Tolerance & Rounding Policy (Zero Silent Auto-Approvals)
            </h2>
          </div>
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))',
              gap: '14px',
            }}
          >
            <div
              style={{
                padding: '14px',
                borderRadius: 'var(--radius-md)',
                background: 'var(--bg-surface-muted)',
                border: '1px solid var(--border-slate)',
              }}
            >
              <div style={{ fontWeight: 600, fontSize: '13px', marginBottom: '4px' }}>
                Default Policy: ₹0.00 Tolerance
              </div>
              <p style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
                By default, quantity, rate, and tax rounding tolerances are set to{' '}
                <strong className="tabular-nums">₹0.00</strong> using exact Python{' '}
                <code>Decimal</code> arithmetic (HALF_UP). Even a ₹0.01 variance is surfaced
                unless configured otherwise.
              </p>
            </div>
            <div
              style={{
                padding: '14px',
                borderRadius: 'var(--radius-md)',
                background: 'var(--status-success-bg)',
                border: '1px solid var(--status-success-border)',
              }}
            >
              <div
                style={{
                  fontWeight: 600,
                  fontSize: '13px',
                  color: 'var(--status-success)',
                  marginBottom: '4px',
                }}
              >
                Example: ₹0.01 Rounding Policy → ₹0.01 Matched
              </div>
              <p style={{ fontSize: '12.5px', color: 'var(--ink-primary)' }}>
                If you configure <span className="tabular-nums">₹0.01</span> rounding tolerance:
                an invoice totaling <span className="tabular-nums">₹11,800.01</span> against
                computed <span className="tabular-nums">₹11,800.00</span> (delta{' '}
                <strong className="tabular-nums">₹0.01</strong>) clears as{' '}
                <strong>MATCHED</strong>.
              </p>
            </div>
            <div
              style={{
                padding: '14px',
                borderRadius: 'var(--radius-md)',
                background: 'var(--status-critical-bg)',
                border: '1px solid var(--status-critical-border)',
              }}
            >
              <div
                style={{
                  fontWeight: 600,
                  fontSize: '13px',
                  color: 'var(--status-critical)',
                  marginBottom: '4px',
                }}
              >
                Example: ₹0.01 Rounding Policy → ₹0.02 Flagged
              </div>
              <p style={{ fontSize: '12.5px', color: 'var(--ink-primary)' }}>
                With that same <span className="tabular-nums">₹0.01</span> cap, an invoice
                totaling <span className="tabular-nums">₹11,800.02</span> (delta{' '}
                <strong className="tabular-nums">₹0.02</strong>) immediately flags{' '}
                <strong>TOTAL_MISMATCH</strong> for human review.
              </p>
            </div>
          </div>
        </section>

        {/* Downloadable CSV Templates & Field Dictionary */}
        <section className="card card-padded">
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: '12px',
              marginBottom: '14px',
              flexWrap: 'wrap',
            }}
          >
            <div>
              <h2 style={{ fontSize: '16px', fontWeight: 700 }}>
                Downloadable CSV Templates & Field Dictionary
              </h2>
              <p style={{ fontSize: '13px', color: 'var(--ink-secondary)', marginTop: '2px' }}>
                Prepare invoices, POs, and GRNs cleanly or test with synthetic PO-1042 fixtures.
              </p>
            </div>
          </div>

          {templatesQuery.data && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '10px' }}>
                {templatesQuery.data.templates.map((tpl) => (
                  <button
                    key={tpl.name}
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={downloadingFile === tpl.name}
                    onClick={() => handleDownload(tpl.name)}
                  >
                    <Download size={14} />
                    <span>{tpl.name}</span>
                    <span style={{ color: 'var(--ink-secondary)', fontSize: '11.5px' }}>
                      ({formatBytes(tpl.size_bytes)})
                    </span>
                  </button>
                ))}
              </div>

              <div className="card" style={{ overflow: 'hidden' }}>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Field</th>
                        <th>Required For</th>
                        <th>Example</th>
                        <th>Notes</th>
                      </tr>
                    </thead>
                    <tbody>
                      {templatesQuery.data.field_dictionary.map((entry) => (
                        <tr key={entry.field}>
                          <td className="mono" style={{ fontWeight: 600 }}>
                            {entry.field}
                          </td>
                          <td>
                            <div style={{ display: 'flex', gap: '4px', flexWrap: 'wrap' }}>
                              {entry.required_for.map((doc) => (
                                <span key={doc} className="badge badge-indigo">
                                  {doc}
                                </span>
                              ))}
                            </div>
                          </td>
                          <td className="mono">{entry.example}</td>
                          <td style={{ color: 'var(--ink-secondary)' }}>{entry.notes}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
