/**
 * Formatting helpers for INR currency (en-IN grouping), IST timestamps,
 * quantities, file sizes, and human-friendly discrepancy labels.
 */

const INR_FORMATTER = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const NUMBER_FORMATTER = new Intl.NumberFormat('en-IN', {
  minimumFractionDigits: 0,
  maximumFractionDigits: 2,
});

const IST_DATETIME_FORMATTER = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  day: '2-digit',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: true,
});

const IST_DATE_FORMATTER = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  day: '2-digit',
  month: 'short',
  year: 'numeric',
});

export function parseDecimal(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === '') return null;
  const num = typeof value === 'number' ? value : Number(String(value).replace(/,/g, ''));
  return Number.isFinite(num) ? num : null;
}

export function formatCurrency(
  value: string | number | null | undefined,
  currency = 'INR',
): string {
  const num = parseDecimal(value);
  if (num === null) return '—';
  if (!currency || currency.toUpperCase() === 'INR') {
    return INR_FORMATTER.format(num);
  }
  try {
    return new Intl.NumberFormat('en-IN', {
      style: 'currency',
      currency: currency.toUpperCase(),
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(num);
  } catch {
    return `${currency.toUpperCase()} ${num.toFixed(2)}`;
  }
}

export function formatQty(value: string | number | null | undefined): string {
  const num = parseDecimal(value);
  if (num === null) return '—';
  return NUMBER_FORMATTER.format(num);
}

export function formatIstDateTime(isoOrDate: string | Date | null | undefined): string {
  if (!isoOrDate) return '—';
  const d = typeof isoOrDate === 'string' ? new Date(isoOrDate) : isoOrDate;
  if (Number.isNaN(d.getTime())) return String(isoOrDate);
  return `${IST_DATETIME_FORMATTER.format(d)} IST`;
}

export function formatIstDate(isoOrDate: string | Date | null | undefined): string {
  if (!isoOrDate) return '—';
  const d = typeof isoOrDate === 'string' ? new Date(isoOrDate) : isoOrDate;
  if (Number.isNaN(d.getTime())) return String(isoOrDate);
  return IST_DATE_FORMATTER.format(d);
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

const REASON_LABELS: Record<string, string> = {
  MATCHED: 'Clean Match',
  PARTIAL_DELIVERY: 'Partial Delivery',
  MISSING_RECEIPT: 'Missing Receipt (GRN)',
  PRICE_MISMATCH: 'Price Mismatch',
  TAX_MISMATCH: 'Tax Mismatch',
  TOTAL_MISMATCH: 'Total Arithmetic Mismatch',
  UNIT_AMBIGUITY: 'Unit Ambiguity',
  AMBIGUOUS_PO: 'Ambiguous PO Match',
  MISSING_PO: 'Missing Purchase Order',
  WEAK_OCR: 'Weak OCR Confidence',
  CONFIRMED_DUPLICATE: 'Confirmed Duplicate',
  POSSIBLE_DUPLICATE: 'Possible Duplicate',
  CURRENCY_MISMATCH: 'Currency Mismatch',
  UNSUPPORTED_DOC_TYPE: 'Unsupported Document Type',
  OVER_BILLED_CAPACITY: 'Over-Billed PO Capacity',
  SKU_UNMATCHED: 'Unmatched Line SKU',
  CANCELLED_DOC: 'Cancelled Document',
};

export function humanizeReasonCode(code: string | null | undefined): string {
  if (!code) return 'General Review';
  return REASON_LABELS[code] ?? code.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export interface BadgeMeta {
  label: string;
  tone: 'success' | 'override' | 'warning' | 'critical' | 'neutral' | 'indigo';
  description: string;
}

export function getStatusMeta(status: string | null | undefined): BadgeMeta {
  switch (status) {
    case 'MATCHED':
      return {
        label: 'Matched',
        tone: 'success',
        description: 'All lines, receipts, rates, and totals verified within strict policy.',
      };
    case 'RESOLVED_OVERRIDE':
      return {
        label: 'Human Override',
        tone: 'override',
        description: 'Cleared manually by an authorized reviewer with a recorded audit reason.',
      };
    case 'NEEDS_REVIEW':
      return {
        label: 'Needs Review',
        tone: 'critical',
        description: 'Contains an unverified discrepancy or missing evidence before payment.',
      };
    case 'IN_REVIEW':
      return {
        label: 'In Review',
        tone: 'indigo',
        description: 'Assigned to a reviewer for active verification.',
      };
    case 'ON_HOLD':
      return {
        label: 'On Hold',
        tone: 'warning',
        description: 'Deferred pending supplier clarification or GRN arrival.',
      };
    case 'STALE':
      return {
        label: 'Stale — Rerun Required',
        tone: 'warning',
        description: 'Underlying extraction, receipt, or policy changed after prior review.',
      };
    case 'DUPLICATE':
      return {
        label: 'Duplicate',
        tone: 'neutral',
        description: 'Confirmed duplicate excluded from exposure & capacity allocation.',
      };
    default:
      return {
        label: status || 'Unknown',
        tone: 'neutral',
        description: 'Status recorded by reconciliation engine.',
      };
  }
}

export function getSeverityMeta(severity: string | null | undefined): {
  label: string;
  tone: 'critical' | 'warning' | 'indigo' | 'neutral';
} {
  switch (severity) {
    case 'CRITICAL':
      return { label: 'Critical', tone: 'critical' };
    case 'HIGH':
      return { label: 'High', tone: 'critical' };
    case 'MEDIUM':
      return { label: 'Medium', tone: 'warning' };
    case 'LOW':
      return { label: 'Low', tone: 'indigo' };
    default:
      return { label: 'None', tone: 'neutral' };
  }
}
