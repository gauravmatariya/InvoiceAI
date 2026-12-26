import { beforeEach, describe, expect, it } from 'vitest';
import {
  buildAuthHeaders,
  clearAllStoredSessions,
  readStoredSession,
  storePrivateAuth,
  storeSampleSession,
} from '../lib/api';

describe('API client auth & sample isolation', () => {
  beforeEach(() => {
    clearAllStoredSessions();
  });

  it('sends only X-Sample-Session when in sample mode', () => {
    storeSampleSession('11111111-1111-1111-1111-111111111111');
    const headers = buildAuthHeaders();
    expect(headers['X-Sample-Session']).toBe(
      '11111111-1111-1111-1111-111111111111',
    );
    expect(headers.Authorization).toBeUndefined();
    expect(headers['X-Organization-Id']).toBeUndefined();
  });

  it('clears sample session when storing private workspace auth', () => {
    storeSampleSession('11111111-1111-1111-1111-111111111111');
    storePrivateAuth('jwt-token-xyz', 'org-abc');

    const stored = readStoredSession();
    expect(stored.sampleSessionId).toBeNull();
    expect(stored.accessToken).toBe('jwt-token-xyz');
    expect(stored.activeOrganizationId).toBe('org-abc');

    const headers = buildAuthHeaders();
    expect(headers.Authorization).toBe('Bearer jwt-token-xyz');
    expect(headers['X-Organization-Id']).toBe('org-abc');
    expect(headers['X-Sample-Session']).toBeUndefined();
  });

  it('clears private auth when entering sample mode', () => {
    storePrivateAuth('jwt-token-xyz', 'org-abc');
    storeSampleSession('22222222-2222-2222-2222-222222222222');

    const stored = readStoredSession();
    expect(stored.accessToken).toBeNull();
    expect(stored.activeOrganizationId).toBeNull();
    expect(stored.sampleSessionId).toBe('22222222-2222-2222-2222-222222222222');

    const headers = buildAuthHeaders();
    expect(headers.Authorization).toBeUndefined();
    expect(headers['X-Sample-Session']).toBe(
      '22222222-2222-2222-2222-222222222222',
    );
  });

  it('prevents mixing private and sample headers even if both exist in localStorage', () => {
    window.localStorage.setItem('invoiceai_access_token', 'jwt-123');
    window.localStorage.setItem('invoiceai_active_org_id', 'org-999');
    window.localStorage.setItem('invoiceai_sample_session', 'sample-999');

    const headers = buildAuthHeaders();
    expect(headers.Authorization).toBe('Bearer jwt-123');
    expect(headers['X-Organization-Id']).toBe('org-999');
    expect(headers['X-Sample-Session']).toBeUndefined();
  });
});
