import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { BrandMark } from '../components/BrandMark';
import { CaseStatusBadge, UnknownExposureBadge } from '../components/StatusBadges';
import {
  formatCurrency,
  formatIstDateTime,
  getStatusMeta,
  humanizeReasonCode,
} from '../lib/format';

describe('INR & IST formatting', () => {
  it('formats Indian Rupee grouping correctly', () => {
    expect(formatCurrency('125000.00', 'INR')).toBe('₹1,25,000.00');
    expect(formatCurrency('10000.00', 'INR')).toBe('₹10,000.00');
    expect(formatCurrency('0.01', 'INR')).toBe('₹0.01');
    expect(formatCurrency(null, 'INR')).toBe('—');
  });

  it('formats UTC timestamps in Asia/Kolkata IST', () => {
    const formatted = formatIstDateTime('2025-11-10T06:30:00Z');
    expect(formatted).toContain('IST');
    expect(formatted).toContain('2025');
  });

  it('humanizes discrepancy reason codes cleanly', () => {
    expect(humanizeReasonCode('PARTIAL_DELIVERY')).toBe('Partial Delivery');
    expect(humanizeReasonCode('UNIT_AMBIGUITY')).toBe('Unit Ambiguity');
  });
});

describe('Status badge distinction & BrandMark', () => {
  it('distinguishes MATCHED from RESOLVED_OVERRIDE cleanly', () => {
    const matchedMeta = getStatusMeta('MATCHED');
    const overrideMeta = getStatusMeta('RESOLVED_OVERRIDE');
    expect(matchedMeta.tone).toBe('success');
    expect(overrideMeta.tone).toBe('override');

    const { container } = render(
      <div>
        <CaseStatusBadge status="MATCHED" />
        <CaseStatusBadge status="RESOLVED_OVERRIDE" />
        <UnknownExposureBadge />
      </div>,
    );

    expect(screen.getByText('Matched')).toBeInTheDocument();
    expect(screen.getByText('Human Override')).toBeInTheDocument();
    expect(screen.getByText('Unknown Exposure')).toBeInTheDocument();
    expect(container.querySelector('.badge-success')).toBeInTheDocument();
    expect(container.querySelector('.badge-override')).toBeInTheDocument();
  });

  it('renders original InvoiceAI brand mark SVG + wordmark', () => {
    const { container } = render(<BrandMark />);
    expect(screen.getByText('Exception Desk')).toBeInTheDocument();
    expect(container.querySelector('svg')).toBeInTheDocument();
  });
});
