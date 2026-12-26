import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  CheckCircle2,
  Edit3,
  FileSpreadsheet,
  FileText,
  FolderPlus,
  Loader2,
  Play,
  RefreshCw,
  ScanText,
  ShieldAlert,
  Trash2,
  UploadCloud,
  XCircle,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api, ApiError, fetchAuthorizedBlob } from '../lib/api';
import { formatBytes, formatIstDateTime } from '../lib/format';
import { runClientOcrOnBlob, type OcrProgressUpdate } from '../lib/ocr';
import type { BatchOut, DocType, SourceFileOut } from '../types/api';
import { ExtractionEditorModal } from '../components/ExtractionEditorModal';
import { SpreadsheetMapperDrawer } from '../components/SpreadsheetMapperDrawer';
import { EmptyPanel, ErrorPanel, LoadingPanel } from '../components/UiStates';

const MAX_DIRECT_BYTES = 4_194_304; // 4 MB
const MAX_BATCH_FILES = 20;

interface LocalUploadItem {
  localId: string;
  filename: string;
  sizeBytes: number;
  docType: DocType;
  progressPct: number;
  state: 'uploading' | 'done' | 'error';
  errorMessage?: string;
  fileObj?: File;
}

const DOC_TYPE_CARDS: Array<{
  type: DocType;
  title: string;
  hint: string;
}> = [
  { type: 'INVOICE', title: 'Supplier Invoices', hint: 'PDF, Scanned PDF/Image, CSV, XLSX' },
  { type: 'PO', title: 'Purchase Orders (PO)', hint: 'PDF, CSV, XLSX' },
  { type: 'GRN', title: 'Goods Receipts (GRN)', hint: 'CSV, XLSX, PDF' },
];

export function ReconciliationsPage() {
  const { mode, activeOrganization, openAuthModal, enterSampleMode } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const isNewMode = location.pathname.endsWith('/new');

  const batchesQuery = useQuery({
    queryKey: ['batches', mode, activeOrganization?.id],
    queryFn: () => api.listBatches(),
    enabled: mode !== 'anonymous',
  });

  const [activeBatch, setActiveBatch] = useState<BatchOut | null>(null);
  const [batchTitle, setBatchTitle] = useState(
    () => `Reconciliation ${new Date().toLocaleDateString('en-IN', { month: 'short', year: 'numeric' })}`,
  );
  const [periodLabel, setPeriodLabel] = useState('FY 2025-26');
  const [creatingBatch, setCreatingBatch] = useState(false);

  const [selectedDocType, setSelectedDocType] = useState<DocType>('INVOICE');
  const [uploadedFiles, setUploadedFiles] = useState<SourceFileOut[]>([]);
  const [pendingUploads, setPendingUploads] = useState<LocalUploadItem[]>([]);
  const [dragOverType, setDragOverType] = useState<DocType | null>(null);
  const [globalError, setGlobalError] = useState<string | null>(null);

  // Client-side OCR state
  const [ocrRunningFileId, setOcrRunningFileId] = useState<string | null>(null);
  const [ocrProgress, setOcrProgress] = useState<OcrProgressUpdate | null>(null);
  const ocrAbortRef = useRef<AbortController | null>(null);

  // Drawers/Modals
  const [mapperFile, setMapperFile] = useState<SourceFileOut | null>(null);
  const [editorFile, setEditorFile] = useState<SourceFileOut | null>(null);

  // Reconcile run progress
  const [reconciling, setReconciling] = useState(false);
  const [reconcileStep, setReconcileStep] = useState<string>('');

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!activeBatch && batchesQuery.data && batchesQuery.data.length > 0 && !isNewMode) {
      const first = batchesQuery.data[0];
      if (first) {
        setActiveBatch(first);
        if (first.files) setUploadedFiles(first.files);
      }
    }
  }, [batchesQuery.data, activeBatch, isNewMode]);

  // Pre-reconciliation summary counts (must sit above any early return per Rules of Hooks)
  const readiness = useMemo(() => {
    let accepted = 0;
    let duplicate = 0;
    let incomplete = 0;
    let rejected = 0;

    for (const f of uploadedFiles) {
      const st = (f.status || '').toUpperCase();
      if (st === 'REJECTED' || st === 'ERROR' || st === 'FAILED') {
        rejected += 1;
      } else if (st === 'DUPLICATE' || st === 'CONFIRMED_DUPLICATE') {
        duplicate += 1;
      } else if (st === 'NEEDS_OCR' || st === 'NEEDS_MAPPING' || st === 'INCOMPLETE') {
        incomplete += 1;
      } else {
        accepted += 1;
      }
    }
    for (const p of pendingUploads) {
      if (p.state === 'error') rejected += 1;
      else incomplete += 1;
    }

    return { accepted, duplicate, incomplete, rejected };
  }, [uploadedFiles, pendingUploads]);

  if (mode === 'anonymous') {
    return (
      <EmptyPanel
        title="Sign in or launch a sample batch to reconcile documents"
        description="Uploading private supplier invoices, POs, and GRNs requires an authenticated workspace. You can also explore PO-1042 in Sample Mode."
        actions={
          <>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => openAuthModal('register')}
            >
              Create Private Workspace
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => enterSampleMode()}
            >
              Explore Sample Batch
            </button>
          </>
        }
      />
    );
  }

  const ensureBatch = async (): Promise<BatchOut> => {
    if (activeBatch) return activeBatch;
    setCreatingBatch(true);
    try {
      const created = await api.createBatch({
        title: batchTitle.trim() || 'AP Reconciliation Batch',
        period_label: periodLabel.trim() || 'FY 2025-26',
      });
      setActiveBatch(created);
      await queryClient.invalidateQueries({ queryKey: ['batches'] });
      return created;
    } finally {
      setCreatingBatch(false);
    }
  };

  const handleCreateNewBatch = async (e: React.FormEvent) => {
    e.preventDefault();
    setGlobalError(null);
    setUploadedFiles([]);
    setPendingUploads([]);
    try {
      const created = await api.createBatch({
        title: batchTitle.trim() || 'AP Reconciliation Batch',
        period_label: periodLabel.trim() || 'FY 2025-26',
      });
      setActiveBatch(created);
      await queryClient.invalidateQueries({ queryKey: ['batches'] });
    } catch (err) {
      setGlobalError(
        err instanceof ApiError ? err.message : 'Unable to create reconciliation batch.',
      );
    }
  };

  const runBrowserOcrForFile = async (sourceFile: SourceFileOut, localBlob?: Blob) => {
    ocrAbortRef.current?.abort();
    const controller = new AbortController();
    ocrAbortRef.current = controller;
    setOcrRunningFileId(sourceFile.id);
    setOcrProgress({
      page: 0,
      totalPages: sourceFile.page_count || 1,
      progressPct: 2,
      statusLabel: 'Preparing file for client-side OCR...',
    });

    try {
      let blob = localBlob;
      let mime = sourceFile.mime_type;
      if (!blob) {
        const fetched = await fetchAuthorizedBlob(
          `/api/files/${encodeURIComponent(sourceFile.id)}/content`,
          controller.signal,
        );
        blob = fetched.blob;
        mime = fetched.contentType || mime;
      }

      const pages = await runClientOcrOnBlob(blob, mime, {
        signal: controller.signal,
        onProgress: (upd) => setOcrProgress(upd),
      });

      const updated = await api.submitOcr(sourceFile.id, pages);
      setUploadedFiles((prev) =>
        prev.map((f) => (f.id === updated.id ? updated : f)),
      );
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        setGlobalError(`Cancelled browser OCR for ${sourceFile.filename}.`);
      } else {
        setGlobalError(
          err instanceof Error
            ? `OCR failed for ${sourceFile.filename}: ${err.message}`
            : `OCR failed for ${sourceFile.filename}.`,
        );
      }
    } finally {
      setOcrRunningFileId(null);
      setOcrProgress(null);
      ocrAbortRef.current = null;
    }
  };

  const uploadSingleFile = async (file: File, docType: DocType, retryLocalId?: string) => {
    const localId = retryLocalId ?? `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;

    if (uploadedFiles.length + pendingUploads.length >= MAX_BATCH_FILES && !retryLocalId) {
      setGlobalError(`Maximum ${MAX_BATCH_FILES} files per batch exceeded.`);
      return;
    }

    if (file.size > MAX_DIRECT_BYTES) {
      setPendingUploads((prev) => [
        ...prev.filter((p) => p.localId !== localId),
        {
          localId,
          filename: file.name,
          sizeBytes: file.size,
          docType,
          progressPct: 0,
          state: 'error',
          errorMessage: `File exceeds the 4 MB direct upload limit (${formatBytes(file.size)}). Compress or use a file under 4 MB.`,
          fileObj: file,
        },
      ]);
      return;
    }

    setPendingUploads((prev) => [
      ...prev.filter((p) => p.localId !== localId),
      {
        localId,
        filename: file.name,
        sizeBytes: file.size,
        docType,
        progressPct: 10,
        state: 'uploading',
        fileObj: file,
      },
    ]);

    try {
      const batch = await ensureBatch();
      const createdFiles = await api.uploadBatchFile(batch.id, file, docType, (pct) => {
        setPendingUploads((prev) =>
          prev.map((p) => (p.localId === localId ? { ...p, progressPct: pct } : p)),
        );
      });

      setPendingUploads((prev) => prev.filter((p) => p.localId !== localId));
      setUploadedFiles((prev) => {
        const next = [...prev];
        for (const f of createdFiles) {
          if (!next.some((existing) => existing.id === f.id)) {
            next.push(f);
          }
        }
        return next;
      });

      // Trigger client-side OCR automatically if backend flagged NEEDS_OCR
      const needsOcrFile = createdFiles.find((f) => f.status === 'NEEDS_OCR');
      if (needsOcrFile) {
        void runBrowserOcrForFile(needsOcrFile, file);
      }
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : 'Upload failed. You can retry or remove this file.';
      setPendingUploads((prev) =>
        prev.map((p) =>
          p.localId === localId ? { ...p, state: 'error', errorMessage: msg } : p,
        ),
      );
    }
  };

  const handleFilesChosen = async (fileList: FileList | null, docType: DocType) => {
    if (!fileList || fileList.length === 0) return;
    setGlobalError(null);
    const arr = Array.from(fileList);
    for (const f of arr) {
      await uploadSingleFile(f, docType);
    }
  };

  const handleRemoveFile = async (fileId: string) => {
    try {
      await api.deleteFile(fileId);
      setUploadedFiles((prev) => prev.filter((f) => f.id !== fileId));
    } catch (err) {
      setGlobalError(err instanceof ApiError ? err.message : 'Unable to delete file.');
    }
  };

  const handleRunReconciliation = async () => {
    if (!activeBatch) return;
    setGlobalError(null);
    setReconciling(true);
    setReconcileStep('1/3 Validating extracted headers, PO lines & GRN receipts...');
    try {
      const timer1 = window.setTimeout(() => {
        setReconcileStep('2/3 Running deterministic 3-way match & TF-IDF SKU ranking...');
      }, 450);
      await api.reconcileBatch(activeBatch.id);
      window.clearTimeout(timer1);
      setReconcileStep('3/3 Preparing exception queue sorted by severity & exposure...');
      await queryClient.invalidateQueries({ queryKey: ['batches'] });
      await queryClient.invalidateQueries({ queryKey: ['overview'] });
      await queryClient.invalidateQueries({ queryKey: ['cases'] });
      navigate(
        `/exceptions?batch_id=${encodeURIComponent(activeBatch.id)}&sort_by=known_exposure_amount&sort_dir=desc`,
      );
    } catch (err) {
      setGlobalError(
        err instanceof ApiError ? err.message : 'Unable to run batch reconciliation.',
      );
    } finally {
      setReconciling(false);
      setReconcileStep('');
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
      <div className="page-header" style={{ marginBottom: 0 }}>
        <div>
          <h1 className="page-title">Reconciliations & Upload Workbench</h1>
          <p className="page-subtitle">
            Upload supplier invoices, POs, and GRNs, complete browser OCR or column mapping, and
            run deterministic 3-way matching.
          </p>
        </div>
        {!isNewMode && (
          <Link
            to="/reconciliations/new"
            className="btn btn-primary"
            onClick={() => {
              setActiveBatch(null);
              setUploadedFiles([]);
              setPendingUploads([]);
            }}
          >
            <FolderPlus size={16} />
            Start new batch
          </Link>
        )}
      </div>

      {/* Existing Batches Quick Bar */}
      {batchesQuery.isLoading && <LoadingPanel label="Loading reconciliation batches..." />}
      {batchesQuery.error && (
        <ErrorPanel
          message={(batchesQuery.error as Error).message}
          onRetry={() => batchesQuery.refetch()}
        />
      )}

      {batchesQuery.data && batchesQuery.data.length > 0 && (
        <section className="card card-padded">
          <h2 style={{ fontSize: '14.5px', fontWeight: 700, marginBottom: '10px' }}>
            Recent Batches in {activeOrganization?.name}
          </h2>
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))',
              gap: '10px',
            }}
          >
            {batchesQuery.data.map((b) => {
              const isSelected = activeBatch?.id === b.id;
              return (
                <div
                  key={b.id}
                  className="card"
                  style={{
                    padding: '12px 14px',
                    borderColor: isSelected ? 'var(--accent-indigo)' : 'var(--border-slate)',
                    background: isSelected ? 'var(--accent-indigo-soft)' : 'var(--bg-surface)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '6px',
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: '8px',
                    }}
                  >
                    <strong className="truncate">{b.title}</strong>
                    <span className="badge badge-neutral">{b.status}</span>
                  </div>
                  <div style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>
                    {b.period_label} · Policy v{b.policy_version} ·{' '}
                    {formatIstDateTime(b.updated_at)}
                  </div>
                  <div style={{ display: 'flex', gap: '8px', marginTop: '4px' }}>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => {
                        setActiveBatch(b);
                        setUploadedFiles(b.files ?? []);
                      }}
                    >
                      Select batch
                    </button>
                    <Link
                      to={`/exceptions?batch_id=${encodeURIComponent(b.id)}`}
                      className="btn btn-ghost btn-sm"
                    >
                      View exceptions
                    </Link>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* Batch Creation & Upload Limit Banner */}
      <section className="card card-padded" style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
        <div
          className="banner banner-indigo"
          role="note"
          style={{ alignItems: 'center' }}
        >
          <div>
            <strong>Upload Limits & Supported Formats:</strong> Max <strong>4 MB</strong> per
            direct upload (15 MB signed cloud upload), up to <strong>20 files / 50 MB</strong> per
            batch. Accepts PDF, scanned PDF/PNG/JPEG/WEBP (client-side OCR), CSV, and XLSX.
            Password-protected PDFs are rejected safely.
          </div>
        </div>

        <form
          onSubmit={handleCreateNewBatch}
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))',
            gap: '12px',
            alignItems: 'end',
          }}
        >
          <div className="field">
            <label className="field-label" htmlFor="batch-title-input">
              Batch Name
            </label>
            <input
              id="batch-title-input"
              className="input"
              value={batchTitle}
              onChange={(e) => setBatchTitle(e.target.value)}
              placeholder="e.g., Nov 2025 Vendor Run"
              required
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="batch-period-input">
              Reporting Period
            </label>
            <input
              id="batch-period-input"
              className="input"
              value={periodLabel}
              onChange={(e) => setPeriodLabel(e.target.value)}
              placeholder="FY 2025-26"
              required
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="upload-doc-type">
              Default Document Type
            </label>
            <select
              id="upload-doc-type"
              className="select"
              value={selectedDocType}
              onChange={(e) => setSelectedDocType(e.target.value as DocType)}
            >
              <option value="INVOICE">INVOICE — Supplier Invoice</option>
              <option value="PO">PO — Purchase Order</option>
              <option value="GRN">GRN — Goods Receipt Note</option>
              <option value="CREDIT_NOTE">CREDIT_NOTE — Credit Note</option>
              <option value="RETURN">RETURN — Material Return</option>
              <option value="AUTO">AUTO — Detect Automatically</option>
            </select>
          </div>
          <div>
            <button type="submit" className="btn btn-secondary" disabled={creatingBatch}>
              <FolderPlus size={15} />
              {activeBatch ? 'Create New Batch' : creatingBatch ? 'Creating...' : 'Create Batch'}
            </button>
          </div>
        </form>

        {activeBatch && (
          <div style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
            Active batch: <strong style={{ color: 'var(--ink-primary)' }}>{activeBatch.title}</strong>{' '}
            ({activeBatch.period_label})
          </div>
        )}

        {/* Labelled Drop Zones */}
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
            gap: '12px',
          }}
        >
          {DOC_TYPE_CARDS.map((zone) => {
            const isDrag = dragOverType === zone.type;
            return (
              <div
                key={zone.type}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragOverType(zone.type);
                }}
                onDragLeave={() => setDragOverType(null)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDragOverType(null);
                  void handleFilesChosen(e.dataTransfer.files, zone.type);
                }}
                style={{
                  border: `2px dashed ${isDrag ? 'var(--accent-indigo)' : 'var(--border-strong)'}`,
                  background: isDrag ? 'var(--accent-indigo-soft)' : 'var(--bg-surface-muted)',
                  borderRadius: 'var(--radius-md)',
                  padding: '16px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '8px',
                  alignItems: 'flex-start',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontWeight: 700 }}>
                  <UploadCloud size={17} color="var(--accent-indigo)" />
                  <span>{zone.title}</span>
                </div>
                <div style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>{zone.hint}</div>
                <label className="btn btn-secondary btn-sm" style={{ marginTop: '4px' }}>
                  <span>Choose {zone.type} files</span>
                  <input
                    type="file"
                    multiple
                    accept=".pdf,.csv,.xlsx,.xls,.png,.jpg,.jpeg,.webp"
                    className="sr-only"
                    onChange={(e) => {
                      void handleFilesChosen(e.target.files, zone.type);
                      e.target.value = '';
                    }}
                  />
                </label>
              </div>
            );
          })}
        </div>

        {/* General Keyboard File Picker for selectedDocType (incl. CREDIT_NOTE / RETURN / AUTO) */}
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept=".pdf,.csv,.xlsx,.xls,.png,.jpg,.jpeg,.webp"
            className="sr-only"
            id="general-file-input"
            onChange={(e) => {
              void handleFilesChosen(e.target.files, selectedDocType);
              e.target.value = '';
            }}
          />
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => fileInputRef.current?.click()}
          >
            <UploadCloud size={14} />
            Upload as {selectedDocType}
          </button>
          <span style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>
            Tip: Use this button for Credit Notes, Returns, or Auto-detected files.
          </span>
        </div>

        {globalError && (
          <div className="banner banner-critical" role="alert">
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <AlertCircle size={16} />
              <span>{globalError}</span>
            </div>
          </div>
        )}

        {/* Active OCR Progress Bar */}
        {ocrRunningFileId && ocrProgress && (
          <div
            className="banner banner-indigo"
            role="status"
            style={{ flexDirection: 'column', gap: '8px' }}
          >
            <div
              style={{
                width: '100%',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: '10px',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontWeight: 600 }}>
                <Loader2 size={15} className="spin" />
                <span>
                  {ocrProgress.statusLabel} ({ocrProgress.progressPct}%)
                </span>
              </div>
              <button
                type="button"
                className="btn btn-danger btn-sm"
                onClick={() => ocrAbortRef.current?.abort()}
              >
                <XCircle size={14} />
                Cancel OCR
              </button>
            </div>
            <div
              style={{
                width: '100%',
                height: '8px',
                borderRadius: '999px',
                background: 'rgba(72, 69, 214, 0.16)',
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  width: `${ocrProgress.progressPct}%`,
                  height: '100%',
                  background: 'var(--accent-indigo)',
                  transition: 'width 150ms linear',
                }}
              />
            </div>
          </div>
        )}

        {/* Pending / Failed Upload Queue */}
        {pendingUploads.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            {pendingUploads.map((item) => (
              <div
                key={item.localId}
                className="card"
                style={{
                  padding: '10px 14px',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: '12px',
                  flexWrap: 'wrap',
                  borderColor:
                    item.state === 'error' ? 'var(--status-critical-border)' : 'var(--border-slate)',
                }}
              >
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 600 }} className="truncate">
                    {item.filename}{' '}
                    <span className="badge badge-neutral">{item.docType}</span>
                  </div>
                  <div
                    style={{
                      fontSize: '12px',
                      color:
                        item.state === 'error'
                          ? 'var(--status-critical)'
                          : 'var(--ink-secondary)',
                    }}
                  >
                    {item.state === 'error'
                      ? item.errorMessage
                      : `Uploading... ${item.progressPct}% (${formatBytes(item.sizeBytes)})`}
                  </div>
                </div>
                <div style={{ display: 'flex', gap: '6px' }}>
                  {item.state === 'error' && item.fileObj && (
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() =>
                        void uploadSingleFile(item.fileObj!, item.docType, item.localId)
                      }
                    >
                      <RefreshCw size={13} />
                      Retry
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    aria-label={`Dismiss ${item.filename}`}
                    onClick={() =>
                      setPendingUploads((prev) => prev.filter((p) => p.localId !== item.localId))
                    }
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Uploaded Source Files List */}
        {uploadedFiles.length > 0 && (
          <div className="card" style={{ overflow: 'hidden' }}>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Filename</th>
                    <th>Doc Type</th>
                    <th>Status</th>
                    <th>Extraction / Confidence</th>
                    <th>Size</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {uploadedFiles.map((file) => {
                    const isSpreadsheet =
                      file.mime_type.includes('csv') ||
                      file.mime_type.includes('sheet') ||
                      /\.(csv|xlsx?)$/i.test(file.filename);
                    const canOcr =
                      file.status === 'NEEDS_OCR' ||
                      file.mime_type.includes('image') ||
                      file.mime_type.includes('pdf');
                    const isError =
                      file.status === 'REJECTED' ||
                      file.status === 'ERROR' ||
                      file.status === 'FAILED';

                    return (
                      <tr key={file.id}>
                        <td style={{ maxWidth: '240px' }}>
                          <div className="truncate" style={{ fontWeight: 600 }} title={file.filename}>
                            {file.filename}
                          </div>
                          {file.error_message && (
                            <div style={{ fontSize: '12px', color: 'var(--status-critical)' }}>
                              {file.error_message}
                            </div>
                          )}
                        </td>
                        <td>
                          <span className="badge badge-indigo">
                            {file.detected_doc_type || file.declared_doc_type}
                          </span>
                        </td>
                        <td>
                          <span
                            className={`badge ${
                              isError
                                ? 'badge-critical'
                                : file.status === 'NEEDS_OCR' || file.status === 'NEEDS_MAPPING'
                                  ? 'badge-warning'
                                  : file.status === 'DUPLICATE'
                                    ? 'badge-neutral'
                                    : 'badge-success'
                            }`}
                          >
                            {file.status}
                          </span>
                        </td>
                        <td style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
                          {file.extraction_method || 'pending'}
                          {file.overall_confidence !== null &&
                            ` · ${Math.round(file.overall_confidence * 100)}% conf.`}
                        </td>
                        <td className="tabular-nums">{formatBytes(file.size_bytes)}</td>
                        <td>
                          <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                            {canOcr && !isError && (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                disabled={ocrRunningFileId !== null}
                                onClick={() => void runBrowserOcrForFile(file)}
                              >
                                <ScanText size={13} />
                                {file.status === 'NEEDS_OCR' ? 'Run OCR' : 'Re-OCR'}
                              </button>
                            )}
                            {isSpreadsheet && !isError && (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                onClick={() => setMapperFile(file)}
                              >
                                <FileSpreadsheet size={13} />
                                Map Columns
                              </button>
                            )}
                            {!isError && (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                onClick={() => setEditorFile(file)}
                              >
                                <Edit3 size={13} />
                                Verify / Edit
                              </button>
                            )}
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              aria-label={`Delete ${file.filename}`}
                              onClick={() => void handleRemoveFile(file.id)}
                            >
                              <Trash2 size={14} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* Pre-Reconciliation Readiness Summary & Run Button */}
        <div
          style={{
            padding: '16px',
            borderRadius: 'var(--radius-md)',
            background: 'var(--bg-surface-muted)',
            border: '1px solid var(--border-slate)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '16px',
            flexWrap: 'wrap',
          }}
        >
          <div style={{ display: 'flex', gap: '16px', flexWrap: 'wrap', alignItems: 'center' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '13px' }}>
              <CheckCircle2 size={15} color="var(--status-success)" />
              <span>
                <strong className="tabular-nums">{readiness.accepted}</strong> Accepted
              </span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '13px' }}>
              <FileText size={15} color="var(--ink-secondary)" />
              <span>
                <strong className="tabular-nums">{readiness.duplicate}</strong> Duplicate
              </span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '13px' }}>
              <ShieldAlert size={15} color="var(--status-warning)" />
              <span>
                <strong className="tabular-nums">{readiness.incomplete}</strong> Incomplete
              </span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '13px' }}>
              <XCircle size={15} color="var(--status-critical)" />
              <span>
                <strong className="tabular-nums">{readiness.rejected}</strong> Rejected
              </span>
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '12px', flexWrap: 'wrap' }}>
            {reconcileStep && (
              <span style={{ fontSize: '12.5px', fontWeight: 600, color: 'var(--accent-indigo)' }}>
                {reconcileStep}
              </span>
            )}
            <button
              type="button"
              className="btn btn-primary"
              disabled={!activeBatch || uploadedFiles.length === 0 || reconciling}
              onClick={handleRunReconciliation}
            >
              {reconciling ? (
                <>
                  <Loader2 size={15} className="spin" />
                  Running reconciliation...
                </>
              ) : (
                <>
                  <Play size={15} />
                  Run reconciliation
                </>
              )}
            </button>
          </div>
        </div>
      </section>

      {mapperFile && (
        <SpreadsheetMapperDrawer
          file={mapperFile}
          onClose={() => setMapperFile(null)}
          onMapped={(updated) => {
            setUploadedFiles((prev) =>
              prev.map((f) => (f.id === updated.id ? updated : f)),
            );
            setMapperFile(null);
          }}
        />
      )}

      {editorFile && (
        <ExtractionEditorModal
          file={editorFile}
          onClose={() => setEditorFile(null)}
          onSaved={() => {
            setEditorFile(null);
            void queryClient.invalidateQueries({ queryKey: ['batches'] });
          }}
        />
      )}
    </div>
  );
}
