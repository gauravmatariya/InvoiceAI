import React, { useEffect, useState } from 'react';
import { AlertTriangle, Check, Plus, Trash2, X } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { api, ApiError } from '../lib/api';
import type { ExtractionLineEdit, SourceFileOut } from '../types/api';
import { EvidenceViewer } from './EvidenceViewer';
import { ErrorPanel, LoadingPanel } from './UiStates';

export function ExtractionEditorModal({
  file,
  onClose,
  onSaved,
}: {
  file: SourceFileOut;
  onClose: () => void;
  onSaved: () => void;
}) {
  const query = useQuery({
    queryKey: ['file-extraction', file.id],
    queryFn: () => api.getExtraction(file.id),
  });

  const [docType, setDocType] = useState('');
  const [supplierName, setSupplierName] = useState('');
  const [gstin, setGstin] = useState('');
  const [docNumber, setDocNumber] = useState('');
  const [docDateRaw, setDocDateRaw] = useState('');
  const [poRef, setPoRef] = useState('');
  const [currency, setCurrency] = useState('INR');
  const [subtotal, setSubtotal] = useState('');
  const [statedTaxTotal, setStatedTaxTotal] = useState('');
  const [grandTotal, setGrandTotal] = useState('');
  const [weakOcrConfirmed, setWeakOcrConfirmed] = useState(false);
  const [lines, setLines] = useState<ExtractionLineEdit[]>([]);
  const [editReason, setEditReason] = useState('');
  const [isDirty, setIsDirty] = useState(false);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    const data = query.data;
    if (!data) return;
    setDocType(data.header.doc_type || file.detected_doc_type || file.declared_doc_type || 'INVOICE');
    setSupplierName(data.header.raw_supplier_name || '');
    setGstin(data.header.raw_gstin || '');
    setDocNumber(data.header.doc_number_raw || '');
    setDocDateRaw(data.header.doc_date_iso || data.header.doc_date_raw || '');
    setPoRef(data.header.po_reference_raw || '');
    setCurrency(data.header.currency || 'INR');
    setSubtotal(data.header.subtotal ?? '');
    setStatedTaxTotal(data.header.stated_tax_total ?? '');
    setGrandTotal(data.header.grand_total ?? '');
    setWeakOcrConfirmed(false);
    setLines(data.lines ?? []);
    setIsDirty(false);
  }, [query.data, file]);

  const requestClose = () => {
    if (isDirty) {
      setConfirmDiscard(true);
    } else {
      onClose();
    }
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        requestClose();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (editReason.trim().length < 2) {
      setErrorMsg('Please enter an audit reason explaining this extraction correction.');
      return;
    }
    setSaving(true);
    setErrorMsg(null);
    try {
      await api.updateExtraction(file.id, {
        doc_type: docType || null,
        raw_supplier_name: supplierName || null,
        raw_gstin: gstin || null,
        doc_number_raw: docNumber || null,
        doc_date_raw: docDateRaw || null,
        po_reference_raw: poRef || null,
        currency: currency || 'INR',
        subtotal: subtotal === '' ? null : subtotal,
        stated_tax_total: statedTaxTotal === '' ? null : statedTaxTotal,
        grand_total: grandTotal === '' ? null : grandTotal,
        weak_ocr_confirmed: weakOcrConfirmed,
        edit_reason: editReason.trim(),
        lines: lines.map((ln, idx) => ({
          ...ln,
          line_number: idx + 1,
          quantity: ln.quantity === '' ? null : ln.quantity,
          unit_price: ln.unit_price === '' ? null : ln.unit_price,
          tax_amount: ln.tax_amount === '' ? null : ln.tax_amount,
          line_total: ln.line_total === '' ? null : ln.line_total,
        })),
      });
      setIsDirty(false);
      onSaved();
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError ? err.message : 'Unable to save extraction edits.',
      );
    } finally {
      setSaving(false);
    }
  };

  const updateLine = (idx: number, patch: Partial<ExtractionLineEdit>) => {
    setIsDirty(true);
    setLines((prev) => prev.map((ln, i) => (i === idx ? { ...ln, ...patch } : ln)));
  };

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) requestClose();
      }}
    >
      <div
        className="modal-panel"
        style={{ maxWidth: '1220px' }}
        role="dialog"
        aria-modal="true"
        aria-labelledby="ext-editor-title"
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '12px',
            marginBottom: '16px',
          }}
        >
          <div>
            <h2 id="ext-editor-title" style={{ fontSize: '18px', fontWeight: 700 }}>
              Verify & Edit Extracted Fields — {file.filename}
            </h2>
            <p style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
              Every correction saves a new extraction version and writes an audit trail entry.
            </p>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-label="Close extraction editor"
            onClick={requestClose}
          >
            <X size={18} />
          </button>
        </div>

        {confirmDiscard && (
          <div className="banner banner-warning" role="alert" style={{ marginBottom: '14px' }}>
            <div>
              <strong>Unsaved changes</strong> — You have edited fields without saving. Discard
              changes?
            </div>
            <div style={{ display: 'flex', gap: '8px' }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setConfirmDiscard(false)}
              >
                Keep editing
              </button>
              <button type="button" className="btn btn-danger btn-sm" onClick={onClose}>
                Discard & close
              </button>
            </div>
          </div>
        )}

        {query.isLoading && <LoadingPanel label="Loading extracted header and lines..." />}
        {query.error && (
          <ErrorPanel
            message={(query.error as Error).message}
            onRetry={() => query.refetch()}
          />
        )}

        {query.data && (
          <div className="ext-editor-grid">
            <form
              onSubmit={handleSave}
              style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}
            >
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
                  gap: '10px',
                }}
              >
                <div className="field">
                  <label className="field-label" htmlFor="ext-doctype">
                    Document Type
                  </label>
                  <select
                    id="ext-doctype"
                    className="select"
                    value={docType}
                    onChange={(e) => {
                      setIsDirty(true);
                      setDocType(e.target.value);
                    }}
                  >
                    <option value="INVOICE">INVOICE</option>
                    <option value="PO">PO</option>
                    <option value="GRN">GRN</option>
                    <option value="CREDIT_NOTE">CREDIT_NOTE</option>
                  </select>
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="ext-docnum">
                    Document Number
                  </label>
                  <input
                    id="ext-docnum"
                    className="input"
                    value={docNumber}
                    onChange={(e) => {
                      setIsDirty(true);
                      setDocNumber(e.target.value);
                    }}
                  />
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="ext-supplier">
                    Supplier Name
                  </label>
                  <input
                    id="ext-supplier"
                    className="input"
                    value={supplierName}
                    onChange={(e) => {
                      setIsDirty(true);
                      setSupplierName(e.target.value);
                    }}
                  />
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="ext-po">
                    PO Reference
                  </label>
                  <input
                    id="ext-po"
                    className="input"
                    value={poRef}
                    onChange={(e) => {
                      setIsDirty(true);
                      setPoRef(e.target.value);
                    }}
                  />
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="ext-gstin">
                    GSTIN
                  </label>
                  <input
                    id="ext-gstin"
                    className="input mono"
                    value={gstin}
                    onChange={(e) => {
                      setIsDirty(true);
                      setGstin(e.target.value);
                    }}
                  />
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="ext-date">
                    Document Date
                  </label>
                  <input
                    id="ext-date"
                    className="input"
                    value={docDateRaw}
                    onChange={(e) => {
                      setIsDirty(true);
                      setDocDateRaw(e.target.value);
                    }}
                    placeholder="YYYY-MM-DD"
                  />
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="ext-subtotal">
                    Subtotal ({currency})
                  </label>
                  <input
                    id="ext-subtotal"
                    className="input tabular-nums"
                    value={subtotal}
                    onChange={(e) => {
                      setIsDirty(true);
                      setSubtotal(e.target.value);
                    }}
                  />
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="ext-tax">
                    Stated Tax ({currency})
                  </label>
                  <input
                    id="ext-tax"
                    className="input tabular-nums"
                    value={statedTaxTotal}
                    onChange={(e) => {
                      setIsDirty(true);
                      setStatedTaxTotal(e.target.value);
                    }}
                  />
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="ext-grand">
                    Grand Total ({currency})
                  </label>
                  <input
                    id="ext-grand"
                    className="input tabular-nums"
                    value={grandTotal}
                    onChange={(e) => {
                      setIsDirty(true);
                      setGrandTotal(e.target.value);
                    }}
                  />
                </div>

                <div className="field">
                  <label className="field-label" htmlFor="ext-currency">
                    Currency
                  </label>
                  <input
                    id="ext-currency"
                    className="input"
                    value={currency}
                    onChange={(e) => {
                      setIsDirty(true);
                      setCurrency(e.target.value.toUpperCase());
                    }}
                  />
                </div>
              </div>

              {/* Line Items */}
              <div>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    marginBottom: '8px',
                  }}
                >
                  <span style={{ fontWeight: 600, fontSize: '13px' }}>
                    Line Items ({lines.length})
                  </span>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => {
                      setIsDirty(true);
                      setLines((prev) => [
                        ...prev,
                        {
                          line_number: prev.length + 1,
                          sku_raw: '',
                          description_raw: '',
                          quantity: '1',
                          unit_raw: 'PCS',
                          unit_price: '0.00',
                        },
                      ]);
                    }}
                  >
                    <Plus size={14} /> Add Line
                  </button>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                  {lines.map((ln, idx) => (
                    <div
                      key={idx}
                      className="ext-line-row"
                    >
                      <input
                        aria-label={`Line ${idx + 1} SKU`}
                        className="input mono"
                        placeholder="SKU"
                        value={ln.sku_raw ?? ''}
                        onChange={(e) => updateLine(idx, { sku_raw: e.target.value })}
                      />
                      <input
                        aria-label={`Line ${idx + 1} Description`}
                        className="input"
                        placeholder="Description"
                        value={ln.description_raw ?? ''}
                        onChange={(e) =>
                          updateLine(idx, { description_raw: e.target.value })
                        }
                      />
                      <input
                        aria-label={`Line ${idx + 1} Qty`}
                        className="input tabular-nums"
                        placeholder="Qty"
                        value={ln.quantity ?? ''}
                        onChange={(e) => updateLine(idx, { quantity: e.target.value })}
                      />
                      <input
                        aria-label={`Line ${idx + 1} Unit`}
                        className="input"
                        placeholder="Unit"
                        value={ln.unit_raw ?? ''}
                        onChange={(e) => updateLine(idx, { unit_raw: e.target.value })}
                      />
                      <input
                        aria-label={`Line ${idx + 1} Rate`}
                        className="input tabular-nums"
                        placeholder="Rate"
                        value={ln.unit_price ?? ''}
                        onChange={(e) => updateLine(idx, { unit_price: e.target.value })}
                      />
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        aria-label={`Remove line ${idx + 1}`}
                        onClick={() => {
                          setIsDirty(true);
                          setLines((prev) => prev.filter((_, i) => i !== idx));
                        }}
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              {query.data.header.weak_ocr && (
                <label
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: '8px',
                    padding: '10px',
                    borderRadius: 'var(--radius-sm)',
                    background: 'var(--status-warning-bg)',
                    border: '1px solid var(--status-warning-border)',
                    color: 'var(--status-warning)',
                    fontSize: '13px',
                    fontWeight: 500,
                  }}
                >
                  <input
                    type="checkbox"
                    checked={weakOcrConfirmed}
                    onChange={(e) => {
                      setIsDirty(true);
                      setWeakOcrConfirmed(e.target.checked);
                    }}
                  />
                  <AlertTriangle size={16} />
                  <span>Confirm weak OCR figures against original scan</span>
                </label>
              )}

              <div className="field">
                <label className="field-label" htmlFor="ext-edit-reason">
                  Audit Edit Reason (required)
                </label>
                <input
                  id="ext-edit-reason"
                  className="input"
                  required
                  minLength={2}
                  value={editReason}
                  onChange={(e) => {
                    setIsDirty(true);
                    setEditReason(e.target.value);
                  }}
                  placeholder="e.g., Corrected OCR unit price from 50O to 500.00 against invoice page 1"
                />
              </div>

              {errorMsg && (
                <div className="banner banner-critical" role="alert">
                  <span>{errorMsg}</span>
                </div>
              )}

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px' }}>
                <button type="button" className="btn btn-secondary" onClick={requestClose}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={saving}>
                  <Check size={15} />
                  {saving ? 'Saving revision...' : 'Save Extraction Revision'}
                </button>
              </div>
            </form>

            <div>
              <EvidenceViewer
                sourceFiles={[file]}
                activeFileId={file.id}
                onSelectFile={() => {}}
              />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
