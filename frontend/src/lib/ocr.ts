import type { OcrPagePayload, OcrWordPayload } from '../types/api';

export interface OcrProgressUpdate {
  page: number;
  totalPages: number;
  progressPct: number;
  statusLabel: string;
}

function clamp01(val: number): number {
  if (!Number.isFinite(val)) return 0;
  return Math.max(0, Math.min(1, Number(val.toFixed(4))));
}

function extractWordsFromPage(
  blocks: Array<{
    paragraphs?: Array<{
      lines?: Array<{
        words?: Array<{
          text: string;
          confidence: number;
          bbox: { x0: number; y0: number; x1: number; y1: number };
        }>;
      }>;
    }>;
  }> | null,
  width: number,
  height: number,
): OcrWordPayload[] {
  if (!blocks || width <= 0 || height <= 0) return [];
  const words: OcrWordPayload[] = [];
  for (const block of blocks) {
    for (const para of block.paragraphs ?? []) {
      for (const line of para.lines ?? []) {
        for (const word of line.words ?? []) {
          const text = word.text.trim();
          if (!text) continue;
          words.push({
            text,
            confidence: Math.round((word.confidence ?? 0) * 100) / 100,
            bbox: {
              x0: clamp01(word.bbox.x0 / width),
              y0: clamp01(word.bbox.y0 / height),
              x1: clamp01(word.bbox.x1 / width),
              y1: clamp01(word.bbox.y1 / height),
            },
          });
        }
      }
    }
  }
  return words;
}

async function renderBlobToImageCanvas(
  blob: Blob,
): Promise<{ canvas: HTMLCanvasElement; width: number; height: number }> {
  const url = URL.createObjectURL(blob);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error('Failed to decode image for OCR.'));
      el.src = url;
    });
    const canvas = document.createElement('canvas');
    canvas.width = img.naturalWidth || img.width || 1200;
    canvas.height = img.naturalHeight || img.height || 1600;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Canvas 2D context unavailable.');
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    return { canvas, width: canvas.width, height: canvas.height };
  } finally {
    URL.revokeObjectURL(url);
  }
}

export async function runClientOcrOnBlob(
  blob: Blob,
  mimeType: string,
  options: {
    signal?: AbortSignal;
    onProgress?: (update: OcrProgressUpdate) => void;
    maxPages?: number;
  } = {},
): Promise<OcrPagePayload[]> {
  const { signal, onProgress, maxPages = 15 } = options;

  if (signal?.aborted) {
    throw new DOMException('OCR cancelled', 'AbortError');
  }

  onProgress?.({
    page: 0,
    totalPages: 1,
    progressPct: 4,
    statusLabel: 'Loading OCR engine in browser...',
  });

  const Tesseract = await import('tesseract.js');
  if (signal?.aborted) {
    throw new DOMException('OCR cancelled', 'AbortError');
  }

  let activePageIndex = 1;
  let totalPageCount = 1;

  const worker = await Tesseract.createWorker('eng', 1, {
    logger: (msg) => {
      if (signal?.aborted) return;
      if (typeof msg.progress === 'number') {
        const pageSlice = 100 / Math.max(1, totalPageCount);
        const base = (activePageIndex - 1) * pageSlice;
        const pct = Math.min(99, Math.round(base + msg.progress * pageSlice));
        onProgress?.({
          page: activePageIndex,
          totalPages: totalPageCount,
          progressPct: pct,
          statusLabel: `OCR page ${activePageIndex} of ${totalPageCount}: ${msg.status}`,
        });
      }
    },
  });

  const abortHandler = () => {
    void worker.terminate();
  };
  signal?.addEventListener('abort', abortHandler, { once: true });

  try {
    const isPdf =
      mimeType === 'application/pdf' || mimeType.toLowerCase().includes('pdf');

    if (!isPdf) {
      totalPageCount = 1;
      activePageIndex = 1;
      const { canvas, width, height } = await renderBlobToImageCanvas(blob);
      if (signal?.aborted) {
        throw new DOMException('OCR cancelled', 'AbortError');
      }
      const result = await worker.recognize(
        canvas,
        {},
        { text: true, blocks: true },
      );
      if (signal?.aborted) {
        throw new DOMException('OCR cancelled', 'AbortError');
      }
      const words = extractWordsFromPage(result.data.blocks, width, height);
      onProgress?.({
        page: 1,
        totalPages: 1,
        progressPct: 100,
        statusLabel: 'OCR complete',
      });
      return [
        {
          page: 1,
          width,
          height,
          text: result.data.text || '',
          confidence: Number(((result.data.confidence ?? 0) / 100).toFixed(4)),
          words,
        },
      ];
    }

    const pdfjs = await import('pdfjs-dist');
    const workerModule = await import('pdfjs-dist/build/pdf.worker.min.mjs?url');
    pdfjs.GlobalWorkerOptions.workerSrc = workerModule.default;

    const buffer = await blob.arrayBuffer();
    if (signal?.aborted) {
      throw new DOMException('OCR cancelled', 'AbortError');
    }

    const pdf = await pdfjs.getDocument({ data: buffer }).promise;
    const pagesToProcess = Math.min(pdf.numPages, maxPages);
    totalPageCount = pagesToProcess;
    const results: OcrPagePayload[] = [];

    for (let pageNum = 1; pageNum <= pagesToProcess; pageNum += 1) {
      if (signal?.aborted) {
        throw new DOMException('OCR cancelled', 'AbortError');
      }
      activePageIndex = pageNum;
      onProgress?.({
        page: pageNum,
        totalPages: pagesToProcess,
        progressPct: Math.round(((pageNum - 1) / pagesToProcess) * 100),
        statusLabel: `Rendering PDF page ${pageNum} of ${pagesToProcess}...`,
      });

      const page = await pdf.getPage(pageNum);
      const viewport = page.getViewport({ scale: 2.0 });
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.floor(viewport.width));
      canvas.height = Math.max(1, Math.floor(viewport.height));
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('Canvas 2D context unavailable.');

      await page.render({ canvas, canvasContext: ctx, viewport }).promise;
      if (signal?.aborted) {
        throw new DOMException('OCR cancelled', 'AbortError');
      }

      const ocrResult = await worker.recognize(
        canvas,
        {},
        { text: true, blocks: true },
      );
      if (signal?.aborted) {
        throw new DOMException('OCR cancelled', 'AbortError');
      }

      const words = extractWordsFromPage(
        ocrResult.data.blocks,
        canvas.width,
        canvas.height,
      );
      results.push({
        page: pageNum,
        width: canvas.width,
        height: canvas.height,
        text: ocrResult.data.text || '',
        confidence: Number(((ocrResult.data.confidence ?? 0) / 100).toFixed(4)),
        words,
      });
    }

    onProgress?.({
      page: pagesToProcess,
      totalPages: pagesToProcess,
      progressPct: 100,
      statusLabel: 'OCR complete',
    });

    return results;
  } finally {
    signal?.removeEventListener('abort', abortHandler);
    await worker.terminate();
  }
}
