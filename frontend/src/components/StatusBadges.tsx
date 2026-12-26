import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Copy,
  Eye,
  HelpCircle,
  ShieldCheck,
} from 'lucide-react';
import {
  getSeverityMeta,
  getStatusMeta,
  humanizeReasonCode,
} from '../lib/format';

export function CaseStatusBadge({
  status,
  isStale = false,
}: {
  status: string;
  isStale?: boolean;
}) {
  const effectiveStatus = isStale && status !== 'STALE' ? 'STALE' : status;
  const meta = getStatusMeta(effectiveStatus);

  const badgeClass =
    meta.tone === 'success'
      ? 'badge badge-success'
      : meta.tone === 'override'
        ? 'badge badge-override'
        : meta.tone === 'warning'
          ? 'badge badge-warning'
          : meta.tone === 'critical'
            ? 'badge badge-critical'
            : meta.tone === 'indigo'
              ? 'badge badge-indigo'
              : 'badge badge-neutral';

  const Icon =
    effectiveStatus === 'MATCHED'
      ? CheckCircle2
      : effectiveStatus === 'RESOLVED_OVERRIDE'
        ? ShieldCheck
        : effectiveStatus === 'IN_REVIEW'
          ? Eye
          : effectiveStatus === 'ON_HOLD' || effectiveStatus === 'STALE'
            ? Clock
            : effectiveStatus === 'DUPLICATE'
              ? Copy
              : AlertTriangle;

  return (
    <span className={badgeClass} title={meta.description}>
      <Icon size={12} aria-hidden="true" />
      <span>{meta.label}</span>
    </span>
  );
}

export function SeverityBadge({ severity }: { severity: string }) {
  const meta = getSeverityMeta(severity);
  const badgeClass =
    meta.tone === 'critical'
      ? 'badge badge-critical'
      : meta.tone === 'warning'
        ? 'badge badge-warning'
        : meta.tone === 'indigo'
          ? 'badge badge-indigo'
          : 'badge badge-neutral';

  return <span className={badgeClass}>{meta.label}</span>;
}

export function ReasonBadge({ reason }: { reason: string }) {
  return (
    <span className="badge badge-neutral" title={reason}>
      {humanizeReasonCode(reason)}
    </span>
  );
}

export function UnknownExposureBadge() {
  return (
    <span
      className="badge badge-warning"
      title="Exact rupee exposure cannot be computed automatically due to unit/PO/currency ambiguity."
    >
      <HelpCircle size={12} aria-hidden="true" />
      <span>Unknown Exposure</span>
    </span>
  );
}
