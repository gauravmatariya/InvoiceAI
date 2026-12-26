import React, { useEffect, useState } from 'react';
import { AlertTriangle, Check, FileSpreadsheet, X } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { api, ApiError } from '../lib/api';
import type { DocType, SourceFileOut } from '../types/api';
import { ErrorPanel, LoadingPanel } from './UiStates';

const CANONICAL_FIELDS: Array<{ key: string; label: string; required?: boolean }> = [
  { key: 'doc_number', label: 'Document / Invoice / PO / GRN Number', required: true },
  { key: 'po_number', label: 'PO Reference Number' },
  { key: 'supplier_name', label: 'Supplier Name' },
  { key: 'gstin', label: 'Supplier GSTIN' },
  { key: 'doc_date', label: 'Document / Event Date' },
  { key: 'sku', label: 'SKU / Item Code', required: true },
  { key: 'description', label: 'Item Description' },
  { key: 'quantity', label: 'Quantity', required: true },
  { key: 'unit', label: 'Unit (PCS, CTN, KG, etc.)' },
  { key: 'unit_price', label: 'Unit Price / Expected Rate' },
  { key: 'tax_amount', label: 'Tax Amount' },
  { key: 'grand_total', label: 'Grand Total' },
  { key: 'currency', label: 'Currency' },
  { key: 'event_type', label: 'Receipt Event Type (ACCEPTED / REJECTED / RETURNED)' },
];

export function SpreadsheetMapperDrawer({
  file,
  onClose,
  onMapped,
}: {
  file: SourceFileOut;
  onClose: () => void;
  onMapped: (updated: SourceFileOut) => void;
}) {
  const [sheetName, setSheetName] = useState<string>('');
  const [headerRow, setHeaderRow] = useState<number>(1);
  const [docType, setDocType] = useState<DocType>(
    (file.declared_doc_type as DocType) || 'GRN',
  );
  const [columnMap, setColumnMap] = useState<Record<string, string>>({});
  const [saveMappingName, setSaveMappingName] = useState('');
  const [supplierId, setSupplierId] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const previewQuery = useQuery({
    queryKey: ['spreadsheet-preview', file.id, sheetName, headerRow],
    queryFn: () =>
      api.getSpreadsheetPreview(file.id, {
        sheet_name: sheetName || undefined,
        header_row: headerRow,
      }),
  });

  const suppliersQuery = useQuery({
    queryKey: ['suppliers'],
    queryFn: () => api.listSuppliers(),
  });

  useEffect(() => {
    const data = previewQuery.data;
    if (!data) return;
    if (!sheetName && data.active_sheet) {
      setSheetName(data.active_sheet);
    }
    if (data.suggested_doc_type && docType === 'AUTO') {
      setDocType(data.suggested_doc_type as DocType);
    }
    if (data.suggested_map && Object.keys(columnMap).length === 0) {
      setColumnMap(data.suggested_map);
    }
  }, [previewQuery.data, sheetName, docType, columnMap]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  const handleApplySavedMapping = (mappingId: string) => {
    const found = previewQuery.data?.saved_mappings?.find((m) => m.id === mappingId);
    if (!found) return;
    if (found.sheet_name) setSheetName(found.sheet_name);
    setHeaderRow(found.header_row);
    setDocType(found.doc_type as DocType);
    setColumnMap(found.column_map_json);
    if (found.supplier_id) setSupplierId(found.supplier_id);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitError(null);
    setSubmitting(true);
    try {
      const cleanedMap: Record<string, string> = {};
      for (const [k, v] of Object.entries(columnMap)) {
        if (v) cleanedMap[k] = v;
      }
      const updated = await api.saveSpreadsheetMapping(file.id, {
        sheet_name: sheetName || previewQuery.data?.active_sheet || 'Sheet1',
        header_row: headerRow,
        doc_type: docType === 'AUTO' ? 'GRN' : docType,
        column_map: cleanedMap,
        save_mapping_name: saveMappingName.trim() || null,
        supplier_id: supplierId || null,
      });
      onMapped(updated);
    } catch (err) {
      setSubmitError(
        err instanceof ApiError ? err.message : 'Unable to apply column mapping.',
      );
    } finally {
      setSubmitting(false);
    }
  };

  const preview = previewQuery.data;

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="modal-panel modal-panel-wide"
        role="dialog"
        aria-modal="true"
        aria-labelledby="mapper-title"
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
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <FileSpreadsheet size={20} color="var(--accent-indigo)" />
            <div>
              <h2 id="mapper-title" style={{ fontSize: '17px', fontWeight: 700 }}>
                Spreadsheet Column Mapper — {file.filename}
              </h2>
              <p style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
                Read-only text extraction preserves leading zeros (e.g., 0042) and ignores
                formulas.
              </p>
            </div>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-label="Close mapper"
            onClick={onClose}
          >
            <X size={18} />
          </button>
        </div>

        {previewQuery.isLoading && <LoadingPanel label="Inspecting spreadsheet sheets and rows..." />}
        {previewQuery.error && (
          <ErrorPanel
            message={(previewQuery.error as Error).message}
            onRetry={() => previewQuery.refetch()}
          />
        )}

        {preview && (
          <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
            {/* Top Controls */}
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(175px, 1fr))',
                gap: '10px',
              }}
            >
              <div className="field">
                <label className="field-label" htmlFor="map-sheet">
                  Worksheet
                </label>
                <select
                  id="map-sheet"
                  className="select"
                  value={sheetName || preview.active_sheet}
                  onChange={(e) => setSheetName(e.target.value)}
                >
                  {preview.sheets.map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label className="field-label" htmlFor="map-header-row">
                  Header Row (1–50)
                </label>
                <input
                  id="map-header-row"
                  className="input tabular-nums"
                  type="number"
                  min={1}
                  max={50}
                  value={headerRow}
                  onChange={(e) => setHeaderRow(Math.max(1, Number(e.target.value) || 1))}
                />
              </div>

              <div className="field">
                <label className="field-label" htmlFor="map-doc-type">
                  Document Type
                </label>
                <select
                  id="map-doc-type"
                  className="select"
                  value={docType}
                  onChange={(e) => setDocType(e.target.value as DocType)}
                >
                  <option value="INVOICE">Supplier Invoice</option>
                  <option value="PO">Purchase Order (PO)</option>
                  <option value="GRN">Goods Receipt (GRN)</option>
                  <option value="CREDIT_NOTE">Credit Note</option>
                </select>
              </div>

              {preview.saved_mappings && preview.saved_mappings.length > 0 && (
                <div className="field">
                  <label className="field-label" htmlFor="map-template">
                    Apply Saved Vendor Template
                  </label>
                  <select
                    id="map-template"
                    className="select"
                    defaultValue=""
                    onChange={(e) => handleApplySavedMapping(e.target.value)}
                  >
                    <option value="">Choose saved mapping...</option>
                    {preview.saved_mappings.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.name} ({m.doc_type})
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>

            {/* Warnings */}
            {preview.warnings.length > 0 && (
              <div className="banner banner-warning">
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: '8px' }}>
                  <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: '2px' }} />
                  <div>
                    <div style={{ fontWeight: 600 }}>Detected Data Warnings</div>
                    <ul style={{ margin: '4px 0 0 18px', padding: 0 }}>
                      {preview.warnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              </div>
            )}

            {/* Column Mapping Grid */}
            <div>
              <div
                style={{
                  fontWeight: 600,
                  fontSize: '13px',
                  marginBottom: '8px',
                  color: 'var(--ink-primary)',
                }}
              >
                Map Spreadsheet Columns to InvoiceAI Fields
              </div>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
                  gap: '10px',
                }}
              >
                {CANONICAL_FIELDS.map((field) => (
                  <div key={field.key} className="field">
                    <label
                      className="field-label"
                      htmlFor={`col-${field.key}`}
                      style={{ fontSize: '12px' }}
                    >
                      {field.label}
                    </label>
                    <select
                      id={`col-${field.key}`}
                      className="select"
                      value={columnMap[field.key] ?? ''}
                      onChange={(e) =>
                        setColumnMap((prev) => ({ ...prev, [field.key]: e.target.value }))
                      }
                    >
                      <option value="">— Not mapped —</option>
                      {preview.headers.map((h) => (
                        <option key={h} value={h}>
                          {h}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
            </div>

            {/* Preview Table */}
            <div className="card" style={{ overflow: 'hidden' }}>
              <div
                style={{
                  padding: '8px 12px',
                  background: 'var(--bg-surface-muted)',
                  borderBottom: '1px solid var(--border-slate)',
                  fontSize: '12px',
                  fontWeight: 600,
                }}
              >
                Row Preview ({preview.rows.length} sample rows)
              </div>
              <div className="table-wrap" style={{ maxHeight: '220px' }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      {preview.headers.map((h) => (
                        <th key={h}>{h}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {preview.rows.map((row, idx) => (
                      <tr key={idx}>
                        {preview.headers.map((h) => (
                          <td key={h}>{row[h] ?? ''}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Save as reusable vendor mapping */}
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
                gap: '10px',
                padding: '12px',
                borderRadius: 'var(--radius-md)',
                background: 'var(--bg-surface-muted)',
                border: '1px solid var(--border-slate)',
              }}
            >
              <div className="field">
                <label className="field-label" htmlFor="save-mapping-name">
                  Save Mapping Template (optional)
                </label>
                <input
                  id="save-mapping-name"
                  className="input"
                  value={saveMappingName}
                  onChange={(e) => setSaveMappingName(e.target.value)}
                  placeholder="e.g., Mehta Tally GRN Export"
                />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="save-mapping-supplier">
                  Associate Supplier (optional)
                </label>
                <select
                  id="save-mapping-supplier"
                  className="select"
                  value={supplierId}
                  onChange={(e) => setSupplierId(e.target.value)}
                >
                  <option value="">Any supplier</option>
                  {(suppliersQuery.data ?? []).map((sup) => (
                    <option key={sup.id} value={sup.id}>
                      {sup.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {submitError && (
              <div className="banner banner-critical" role="alert">
                <span>{submitError}</span>
              </div>
            )}

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px' }}>
              <button type="button" className="btn btn-secondary" onClick={onClose}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary" disabled={submitting}>
                <Check size={15} />
                {submitting ? 'Applying mapping...' : 'Save & Extract Rows'}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
