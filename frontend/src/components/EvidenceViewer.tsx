import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  FileSpreadsheet,
  FileText,
  Image as ImageIcon,
  ZoomIn,
  ZoomOut,
  AlertCircle,
  Trash2,
} from 'lucide-react';
import { api, ApiError, fetchAuthorizedBlob } from '../lib/api';
import { formatBytes, formatCurrency, formatQty } from '../lib/format';
import type {
  ExtractionPayload,
  SourceFileOut,
  SourcePointer,
} from '../types/api';

export interface HighlightBox {
  page: number;
  bbox: { x0: number; y0: number; x1: number; y1: number };
  label?: string;
}

interface EvidenceViewerProps {
  sourceFiles: SourceFileOut[];
  activeFileId: string | null;
  onSelectFile: (fileId: string) => void;
  activePointer?: SourcePointer | null;
  highlightBoxes?: HighlightBox[];
}

export function EvidenceViewer({
  sourceFiles,
  activeFileId,
  onSelectFile,
  activePointer,
  highlightBoxes = [],
}: EvidenceViewerProps) {
  const activeFile = useMemo(
    () => sourceFiles.find((f) => f.id === activeFileId) ?? sourceFiles[0] ?? null,
    [sourceFiles, activeFileId],
  );

  const [objectUrl, setObjectUrl] = useState<string | null>(null);
  const [contentType, setContentType] = useState<string>('');
  const [blobBuffer, setBlobBuffer] = useState<ArrayBuffer | null>(null);
  const [csvTextPreview, setCsvTextPreview] = useState<string[][] | null>(null);
  const [loadingBinary, setLoadingBinary] = useState(false);
  const [binaryError, setBinaryError] = useState<string | null>(null);
  const [extractionFallback, setExtractionFallback] =
    useState<ExtractionPayload | null>(null);

  const [pageNum, setPageNum] = useState(1);
  const [numPages, setNumPages] = useState(1);
  const [zoom, setZoom] = useState(1.0);
  const [pdfRenderError, setPdfRenderError] = useState<string | null>(null);
  const [pdfRendered, setPdfRendered] = useState(false);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  // Sync page number when user clicks a line/pointer
  useEffect(() => {
    if (activePointer?.page && activePointer.page > 0) {
      setPageNum(activePointer.page);
    }
  }, [activePointer]);

  useEffect(() => {
    if (!activeFile) {
      setObjectUrl(null);
      setBlobBuffer(null);
      setCsvTextPreview(null);
      setExtractionFallback(null);
      return;
    }

    let cancelled = false;
    let createdUrl: string | null = null;
    const controller = new AbortController();

    const load = async () => {
      setLoadingBinary(true);
      setBinaryError(null);
      setPdfRenderError(null);
      setCsvTextPreview(null);
      setBlobBuffer(null);
      setObjectUrl(null);

      // Always fetch structured extraction as a companion / fallback
      try {
        const ext = await api.getExtraction(activeFile.id);
        if (!cancelled) setExtractionFallback(ext);
      } catch {
        if (!cancelled) setExtractionFallback(null);
      }

      if (!activeFile.preview_available || activeFile.file_deleted_at) {
        if (!cancelled) {
          setBinaryError(
            activeFile.file_deleted_at
              ? 'Original document binary was purged under workspace retention policy. Showing preserved structured extraction evidence.'
              : 'Original document preview is unavailable. Showing structured extraction evidence.',
          );
          setLoadingBinary(false);
        }
        return;
      }

      try {
        const { blob, contentType: mime } = await fetchAuthorizedBlob(
          `/api/files/${encodeURIComponent(activeFile.id)}/content`,
          controller.signal,
        );
        if (cancelled) return;

        const effectiveMime = mime || activeFile.mime_type || '';
        setContentType(effectiveMime);

        if (
          effectiveMime.includes('csv') ||
          activeFile.filename.toLowerCase().endsWith('.csv')
        ) {
          const text = await blob.text();
          if (cancelled) return;
          const rows = text
            .split(/\r?\n/)
            .filter((line) => line.trim().length > 0)
            .slice(0, 60)
            .map((line) => line.split(','));
          setCsvTextPreview(rows);
        } else if (effectiveMime.includes('pdf') || activeFile.filename.toLowerCase().endsWith('.pdf')) {
          const buf = await blob.arrayBuffer();
          if (cancelled) return;
          setBlobBuffer(buf);
        } else if (effectiveMime.startsWith('image/')) {
          createdUrl = URL.createObjectURL(blob);
          setObjectUrl(createdUrl);
        }
      } catch (err) {
        if (cancelled) return;
        if (err instanceof DOMException && err.name === 'AbortError') return;
        const msg =
          err instanceof ApiError
            ? err.message
            : 'Unable to load source file preview.';
        setBinaryError(msg);
      } finally {
        if (!cancelled) setLoadingBinary(false);
      }
    };

    void load();

    return () => {
      cancelled = true;
      controller.abort();
      if (createdUrl) {
        URL.revokeObjectURL(createdUrl);
      }
    };
  }, [activeFile]);

  // Render PDF page on canvas via pdfjs-dist
  useEffect(() => {
    if (!blobBuffer) return;
    let cancelled = false;
    let renderTask: { cancel: () => void; promise: Promise<void> } | null = null;

    const renderPdf = async () => {
      try {
        setPdfRenderError(null);
        setPdfRendered(false);
        const pdfjs = await import('pdfjs-dist');
        const workerMod = await import('pdfjs-dist/build/pdf.worker.min.mjs?url');
        pdfjs.GlobalWorkerOptions.workerSrc = workerMod.default;

        const pdf = await pdfjs.getDocument({ data: blobBuffer.slice(0) }).promise;
        if (cancelled) return;
        setNumPages(pdf.numPages);
        const clampedPage = Math.max(1, Math.min(pageNum, pdf.numPages));
        if (clampedPage !== pageNum) {
          setPageNum(clampedPage);
        }

        const page = await pdf.getPage(clampedPage);
        if (cancelled) return;
        const viewport = page.getViewport({ scale: 1.35 * zoom });
        const canvas = canvasRef.current;
        if (!canvas) return;

        canvas.width = Math.max(1, Math.floor(viewport.width));
        canvas.height = Math.max(1, Math.floor(viewport.height));
        const ctx = canvas.getContext('2d');
        if (!ctx) return;

        renderTask = page.render({ canvas, canvasContext: ctx, viewport });
        await renderTask.promise;
        if (!cancelled) setPdfRendered(true);
      } catch (err) {
        if (cancelled) return;
        if (
          err &&
          typeof err === 'object' &&
          'name' in err &&
          (err as { name: string }).name === 'RenderingCancelledException'
        ) {
          return;
        }
        setPdfRenderError(
          err instanceof Error ? err.message : 'Unable to render PDF canvas.',
        );
      }
    };

    void renderPdf();

    return () => {
      cancelled = true;
      renderTask?.cancel();
    };
  }, [blobBuffer, pageNum, zoom]);

  const activeBoxes = useMemo(() => {
    const list: HighlightBox[] = [...highlightBoxes];
    if (activePointer?.bbox) {
      list.push({
        page: activePointer.page ?? activePointer.bbox.page ?? 1,
        bbox: activePointer.bbox,
        label: 'Selected line',
      });
    }
    return list.filter((b) => b.page === pageNum);
  }, [highlightBoxes, activePointer, pageNum]);

  if (sourceFiles.length === 0) {
    return (
      <div className="card card-padded" style={{ color: 'var(--ink-secondary)' }}>
        No source documents linked to this case.
      </div>
    );
  }

  const isPdf =
    Boolean(blobBuffer) ||
    contentType.includes('pdf') ||
    activeFile?.filename.toLowerCase().endsWith('.pdf');
  const isImage =
    Boolean(objectUrl) ||
    contentType.startsWith('image/') ||
    /\.(png|jpe?g|webp)$/i.test(activeFile?.filename || '');

  return (
    <div
      className="card"
      style={{
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
      }}
    >
      {/* Document Type Switcher Tabs */}
      <div
        role="tablist"
        aria-label="Source evidence documents"
        style={{
          display: 'flex',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: '6px',
          padding: '10px 12px',
          borderBottom: '1px solid var(--border-slate)',
          background: 'var(--bg-surface-muted)',
        }}
      >
        {sourceFiles.map((file) => {
          const isSelected = activeFile?.id === file.id;
          const docLabel = file.detected_doc_type || file.declared_doc_type || 'DOC';
          const Icon = file.mime_type.includes('image')
            ? ImageIcon
            : file.mime_type.includes('sheet') ||
                file.mime_type.includes('csv') ||
                /\.(csv|xlsx?)$/i.test(file.filename)
              ? FileSpreadsheet
              : FileText;
          return (
            <button
              key={file.id}
              type="button"
              role="tab"
              aria-selected={isSelected}
              onClick={() => {
                onSelectFile(file.id);
                setPageNum(1);
              }}
              className={`btn btn-sm ${isSelected ? 'btn-primary' : 'btn-secondary'}`}
              style={{ maxWidth: '220px' }}
              title={`${docLabel}: ${file.filename}`}
            >
              <Icon size={14} aria-hidden="true" />
              <span style={{ fontWeight: 700, fontSize: '11px' }}>{docLabel}</span>
              <span className="truncate" style={{ maxWidth: '125px' }}>
                {file.filename}
              </span>
            </button>
          );
        })}
      </div>

      {/* Toolbar */}
      {activeFile && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '8px',
            padding: '8px 12px',
            borderBottom: '1px solid var(--border-slate)',
            fontSize: '12px',
            color: 'var(--ink-secondary)',
            flexWrap: 'wrap',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
            <span className="truncate" style={{ fontWeight: 600, color: 'var(--ink-primary)' }}>
              {activeFile.filename}
            </span>
            <span>· {formatBytes(activeFile.size_bytes)}</span>
            {activeFile.extraction_method && (
              <span className="badge badge-neutral">{activeFile.extraction_method}</span>
            )}
            {activePointer?.row && (
              <span className="badge badge-indigo">
                {activePointer.sheet ? `${activePointer.sheet} · ` : ''}Row {activePointer.row}
              </span>
            )}
          </div>

          {isPdf && blobBuffer && (
            <div style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                aria-label="Previous page"
                disabled={pageNum <= 1}
                onClick={() => setPageNum((p) => Math.max(1, p - 1))}
              >
                <ChevronLeft size={14} />
              </button>
              <span className="tabular-nums" style={{ padding: '0 4px', fontWeight: 500 }}>
                Page {pageNum} / {numPages}
              </span>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                aria-label="Next page"
                disabled={pageNum >= numPages}
                onClick={() => setPageNum((p) => Math.min(numPages, p + 1))}
              >
                <ChevronRight size={14} />
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                aria-label="Zoom out"
                onClick={() => setZoom((z) => Math.max(0.6, Number((z - 0.15).toFixed(2))))}
              >
                <ZoomOut size={14} />
              </button>
              <span className="tabular-nums" style={{ minWidth: '40px', textAlign: 'center' }}>
                {Math.round(zoom * 100)}%
              </span>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                aria-label="Zoom in"
                onClick={() => setZoom((z) => Math.min(2.2, Number((z + 0.15).toFixed(2))))}
              >
                <ZoomIn size={14} />
              </button>
            </div>
          )}
        </div>
      )}

      {/* Viewport */}
      <div
        style={{
          background: '#EDF1F7',
          minHeight: '380px',
          maxHeight: '72vh',
          overflow: 'auto',
          padding: '14px',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          gap: '12px',
        }}
      >
        {loadingBinary && (
          <div style={{ padding: '32px', color: 'var(--ink-secondary)' }}>
            Loading authorized document preview...
          </div>
        )}

        {!loadingBinary && isPdf && blobBuffer && !pdfRenderError && (
          <div
            style={{
              position: 'relative',
              display: 'inline-block',
              background: '#ffffff',
              boxShadow: 'var(--shadow-sm)',
              borderRadius: '4px',
            }}
          >
            <canvas
              ref={canvasRef}
              data-pdf-rendered={pdfRendered ? 'true' : 'false'}
              style={{ display: 'block', maxWidth: '100%', height: 'auto' }}
            />
            {activeBoxes.map((box, idx) => (
              <div
                key={idx}
                aria-label={box.label || 'Highlighted source region'}
                style={{
                  position: 'absolute',
                  left: `${box.bbox.x0 * 100}%`,
                  top: `${box.bbox.y0 * 100}%`,
                  width: `${Math.max(1, (box.bbox.x1 - box.bbox.x0) * 100)}%`,
                  height: `${Math.max(1, (box.bbox.y1 - box.bbox.y0) * 100)}%`,
                  border: '2px solid var(--accent-indigo)',
                  backgroundColor: 'rgba(72, 69, 214, 0.16)',
                  borderRadius: '3px',
                  pointerEvents: 'none',
                }}
              />
            ))}
          </div>
        )}

        {!loadingBinary && isImage && objectUrl && (
          <div
            style={{
              position: 'relative',
              display: 'inline-block',
              maxWidth: '100%',
              background: '#ffffff',
              boxShadow: 'var(--shadow-sm)',
            }}
          >
            <img
              src={objectUrl}
              alt={`Source evidence ${activeFile?.filename || ''}`}
              style={{ display: 'block', maxWidth: '100%', height: 'auto' }}
            />
            {activeBoxes.map((box, idx) => (
              <div
                key={idx}
                style={{
                  position: 'absolute',
                  left: `${box.bbox.x0 * 100}%`,
                  top: `${box.bbox.y0 * 100}%`,
                  width: `${Math.max(1, (box.bbox.x1 - box.bbox.x0) * 100)}%`,
                  height: `${Math.max(1, (box.bbox.y1 - box.bbox.y0) * 100)}%`,
                  border: '2px solid var(--accent-indigo)',
                  backgroundColor: 'rgba(72, 69, 214, 0.16)',
                  borderRadius: '3px',
                  pointerEvents: 'none',
                }}
              />
            ))}
          </div>
        )}

        {!loadingBinary && csvTextPreview && (
          <div className="card" style={{ width: '100%', overflow: 'hidden' }}>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th style={{ width: '54px' }}>Row</th>
                    {(csvTextPreview[0] ?? []).map((cell, i) => (
                      <th key={i}>{cell}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {csvTextPreview.slice(1).map((row, rowIdx) => {
                    const actualRow = rowIdx + 2;
                    const highlighted = activePointer?.row === actualRow;
                    return (
                      <tr
                        key={rowIdx}
                        style={
                          highlighted
                            ? { background: 'var(--accent-indigo-soft)' }
                            : undefined
                        }
                      >
                        <td className="tabular-nums" style={{ color: 'var(--ink-secondary)' }}>
                          {actualRow}
                        </td>
                        {row.map((cell, cellIdx) => (
                          <td key={cellIdx}>{cell}</td>
                        ))}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* Structured Fallback if binary deleted, XLSX, or render unavailable */}
        {!loadingBinary &&
          (binaryError || pdfRenderError || (!blobBuffer && !objectUrl && !csvTextPreview)) && (
            <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '12px' }}>
              {(binaryError || pdfRenderError) && (
                <div className="banner banner-warning">
                  <div style={{ display: 'flex', alignItems: 'flex-start', gap: '8px' }}>
                    {activeFile?.file_deleted_at ? (
                      <Trash2 size={16} style={{ flexShrink: 0, marginTop: '2px' }} />
                    ) : (
                      <AlertCircle size={16} style={{ flexShrink: 0, marginTop: '2px' }} />
                    )}
                    <span>{pdfRenderError || binaryError}</span>
                  </div>
                </div>
              )}

              {extractionFallback && (
                <div className="card" style={{ width: '100%', overflow: 'hidden' }}>
                  <div
                    style={{
                      padding: '12px 14px',
                      borderBottom: '1px solid var(--border-slate)',
                      background: 'var(--bg-surface-muted)',
                      fontWeight: 600,
                      fontSize: '13px',
                    }}
                  >
                    Structured Extraction Evidence ({extractionFallback.header.doc_type || 'Document'})
                  </div>
                  <div
                    style={{
                      padding: '12px 14px',
                      display: 'grid',
                      gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))',
                      gap: '10px',
                      fontSize: '12.5px',
                      borderBottom: '1px solid var(--border-slate)',
                    }}
                  >
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Doc Number</div>
                      <div style={{ fontWeight: 600 }}>
                        {extractionFallback.header.doc_number_raw || '—'}
                      </div>
                    </div>
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Supplier</div>
                      <div style={{ fontWeight: 600 }}>
                        {extractionFallback.header.raw_supplier_name || '—'}
                      </div>
                    </div>
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>PO Reference</div>
                      <div style={{ fontWeight: 600 }}>
                        {extractionFallback.header.po_reference_raw || '—'}
                      </div>
                    </div>
                    <div>
                      <div style={{ color: 'var(--ink-secondary)' }}>Grand Total</div>
                      <div className="tabular-nums" style={{ fontWeight: 600 }}>
                        {formatCurrency(
                          extractionFallback.header.grand_total,
                          extractionFallback.header.currency || 'INR',
                        )}
                      </div>
                    </div>
                  </div>
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>#</th>
                          <th>SKU</th>
                          <th>Description</th>
                          <th className="num">Qty</th>
                          <th>Unit</th>
                          <th className="num">Rate</th>
                          <th>Source Ptr</th>
                        </tr>
                      </thead>
                      <tbody>
                        {extractionFallback.lines.map((ln) => (
                          <tr
                            key={ln.line_number}
                            style={
                              activePointer?.row && ln.source_row === activePointer.row
                                ? { background: 'var(--accent-indigo-soft)' }
                                : undefined
                            }
                          >
                            <td className="tabular-nums">{ln.line_number}</td>
                            <td className="mono">{ln.sku_raw || '—'}</td>
                            <td>{ln.description_raw || '—'}</td>
                            <td className="num">{formatQty(ln.quantity)}</td>
                            <td>{ln.unit_raw || '—'}</td>
                            <td className="num">
                              {formatCurrency(
                                ln.unit_price,
                                extractionFallback.header.currency || 'INR',
                              )}
                            </td>
                            <td style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>
                              {ln.source_sheet ? `${ln.source_sheet} ` : ''}
                              {ln.source_row ? `Row ${ln.source_row}` : ln.source_page ? `p.${ln.source_page}` : '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}
      </div>
    </div>
  );
}
