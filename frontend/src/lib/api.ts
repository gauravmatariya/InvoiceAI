import type {
  AttachReceiptRequest,
  AuthResponse,
  BatchOut,
  BatchReconcileResponse,
  CaseActionRequest,
  CasesListResponse,
  CasesQueryParams,
  ExceptionDetailOut,
  ExceptionListItem,
  ExtractionEditRequest,
  ExtractionPayload,
  LoginRequest,
  OcrPagePayload,
  OrganizationOut,
  OverviewMetrics,
  RegisterRequest,
  ReportSummaryResponse,
  SampleSessionResponse,
  SettingsBundle,
  SourceFileOut,
  SpreadsheetMappingRequest,
  SpreadsheetPreviewResponse,
  SupplierOut,
  TemplatesResponse,
  TolerancePolicyOut,
  TolerancePolicyUpdate,
  VendorAliasOut,
} from '../types/api';

const TOKEN_STORAGE_KEY = 'invoiceai_access_token';
const ORG_STORAGE_KEY = 'invoiceai_active_org_id';
const SAMPLE_STORAGE_KEY = 'invoiceai_sample_session';

export class ApiError extends Error {
  status: number;
  code: string;
  detail: unknown;

  constructor(status: number, code: string, message: string, detail?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export interface AuthHeaderState {
  accessToken: string | null;
  activeOrganizationId: string | null;
  sampleSessionId: string | null;
}

export function readStoredSession(): AuthHeaderState {
  if (typeof window === 'undefined') {
    return { accessToken: null, activeOrganizationId: null, sampleSessionId: null };
  }
  const accessToken = window.localStorage.getItem(TOKEN_STORAGE_KEY);
  const activeOrganizationId = window.localStorage.getItem(ORG_STORAGE_KEY);
  const sampleSessionId = window.localStorage.getItem(SAMPLE_STORAGE_KEY);
  // Strict mutual exclusion: never allow both private token and sample session simultaneously
  if (accessToken) {
    return { accessToken, activeOrganizationId, sampleSessionId: null };
  }
  return { accessToken: null, activeOrganizationId: null, sampleSessionId };
}

export function storePrivateAuth(accessToken: string, activeOrganizationId: string): void {
  if (typeof window === 'undefined') return;
  window.localStorage.removeItem(SAMPLE_STORAGE_KEY);
  window.localStorage.setItem(TOKEN_STORAGE_KEY, accessToken);
  window.localStorage.setItem(ORG_STORAGE_KEY, activeOrganizationId);
}

export function storeActiveOrg(orgId: string): void {
  if (typeof window === 'undefined') return;
  window.localStorage.setItem(ORG_STORAGE_KEY, orgId);
}

export function storeSampleSession(sampleSessionId: string): void {
  if (typeof window === 'undefined') return;
  window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  window.localStorage.removeItem(ORG_STORAGE_KEY);
  window.localStorage.setItem(SAMPLE_STORAGE_KEY, sampleSessionId);
}

export function clearAllStoredSessions(): void {
  if (typeof window === 'undefined') return;
  window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  window.localStorage.removeItem(ORG_STORAGE_KEY);
  window.localStorage.removeItem(SAMPLE_STORAGE_KEY);
}

/**
 * Build isolated authentication headers.
 * Private workspaces send Authorization + X-Organization-Id ONLY.
 * Sample workspaces send X-Sample-Session ONLY.
 * Never mixes private auth and sample headers on the same request.
 */
export function buildAuthHeaders(
  overrideState?: Partial<AuthHeaderState>,
): Record<string, string> {
  const stored = readStoredSession();
  const accessToken =
    overrideState && 'accessToken' in overrideState
      ? overrideState.accessToken ?? null
      : stored.accessToken;
  const activeOrganizationId =
    overrideState && 'activeOrganizationId' in overrideState
      ? overrideState.activeOrganizationId ?? null
      : stored.activeOrganizationId;
  const sampleSessionId =
    overrideState && 'sampleSessionId' in overrideState
      ? overrideState.sampleSessionId ?? null
      : stored.sampleSessionId;

  const headers: Record<string, string> = {};
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
    if (activeOrganizationId) {
      headers['X-Organization-Id'] = activeOrganizationId;
    }
  } else if (sampleSessionId) {
    headers['X-Sample-Session'] = sampleSessionId;
  }
  return headers;
}

type SessionExpiredListener = (err: ApiError) => void;
let sessionExpiredListener: SessionExpiredListener | null = null;

export function onSessionExpired(listener: SessionExpiredListener | null): void {
  sessionExpiredListener = listener;
}

async function parseErrorResponse(res: Response): Promise<ApiError> {
  let code = `HTTP_${res.status}`;
  let message = res.statusText || 'Request failed';
  let detail: unknown = null;

  try {
    const contentType = res.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      const json = (await res.json()) as Record<string, unknown>;
      detail = json.detail ?? json;
      if (typeof json.detail === 'object' && json.detail !== null) {
        const d = json.detail as Record<string, unknown>;
        if (typeof d.code === 'string') code = d.code;
        if (typeof d.message === 'string') message = d.message;
      } else if (typeof json.detail === 'string') {
        message = json.detail;
      } else if (typeof json.message === 'string') {
        message = json.message;
      }
      if (typeof json.code === 'string') code = json.code;
    } else {
      const text = await res.text();
      if (text) message = text.slice(0, 260);
    }
  } catch {
    // keep default status text
  }

  return new ApiError(res.status, code, message, detail);
}

export async function apiRequest<T>(
  path: string,
  options: {
    method?: string;
    body?: unknown;
    headers?: Record<string, string>;
    signal?: AbortSignal;
    skipSessionExpiredHook?: boolean;
  } = {},
): Promise<T> {
  const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData;
  const authHeaders = buildAuthHeaders();
  const headers: Record<string, string> = {
    ...authHeaders,
    ...(options.headers ?? {}),
  };

  let bodyInit: BodyInit | undefined;
  if (options.body !== undefined) {
    if (isFormData) {
      bodyInit = options.body as FormData;
    } else {
      headers['Content-Type'] = 'application/json';
      bodyInit = JSON.stringify(options.body);
    }
  }

  let res: Response;
  try {
    res = await fetch(path, {
      method: options.method ?? 'GET',
      headers,
      body: bodyInit,
      credentials: 'same-origin',
      signal: options.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    throw new ApiError(
      0,
      'NETWORK_ERROR',
      'Unable to reach the reconciliation service. Check your connection and retry.',
    );
  }

  if (!res.ok) {
    const apiErr = await parseErrorResponse(res);
    if (
      res.status === 401 &&
      !options.skipSessionExpiredHook &&
      sessionExpiredListener &&
      !path.startsWith('/api/auth/login') &&
      !path.startsWith('/api/auth/register')
    ) {
      sessionExpiredListener(apiErr);
    }
    throw apiErr;
  }

  if (res.status === 204) {
    return undefined as T;
  }

  const text = await res.text();
  if (!text) return undefined as T;
  return JSON.parse(text) as T;
}

export async function fetchAuthorizedBlob(
  path: string,
  signal?: AbortSignal,
): Promise<{ blob: Blob; contentType: string; filename: string | null }> {
  const res = await fetch(path, {
    method: 'GET',
    headers: buildAuthHeaders(),
    credentials: 'same-origin',
    signal,
  });

  if (!res.ok) {
    throw await parseErrorResponse(res);
  }

  const disposition = res.headers.get('content-disposition') || '';
  const match = disposition.match(/filename="?([^"]+)"?/i);
  const blob = await res.blob();
  return {
    blob,
    contentType: res.headers.get('content-type') || blob.type || 'application/octet-stream',
    filename: match?.[1] ?? null,
  };
}

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && String(v).trim() !== '') {
      sp.set(k, String(v));
    }
  }
  const str = sp.toString();
  return str ? `?${str}` : '';
}

export const api = {
  // Sample Session
  startSampleSession: () =>
    apiRequest<SampleSessionResponse>('/api/sample/session', {
      method: 'POST',
      skipSessionExpiredHook: true,
    }),

  resetSampleSession: () =>
    apiRequest<SampleSessionResponse>('/api/sample/reset', {
      method: 'POST',
    }),

  // Auth & Workspaces
  register: (payload: RegisterRequest) =>
    apiRequest<AuthResponse>('/api/auth/register', {
      method: 'POST',
      body: payload,
      skipSessionExpiredHook: true,
    }),

  login: (payload: LoginRequest) =>
    apiRequest<AuthResponse>('/api/auth/login', {
      method: 'POST',
      body: payload,
      skipSessionExpiredHook: true,
    }),

  logout: () =>
    apiRequest<{ ok: boolean }>('/api/auth/logout', {
      method: 'POST',
      skipSessionExpiredHook: true,
    }),

  me: () =>
    apiRequest<AuthResponse>('/api/auth/me', {
      skipSessionExpiredHook: true,
    }),

  createWorkspace: (payload: {
    name: string;
    base_currency?: string;
    rounding_mode?: string;
  }) =>
    apiRequest<OrganizationOut>('/api/auth/workspaces', {
      method: 'POST',
      body: payload,
    }),

  // Overview & Templates
  getOverview: (params?: { batch_id?: string; period?: string }) =>
    apiRequest<OverviewMetrics>(
      `/api/overview${buildQuery({
        batch_id: params?.batch_id,
        period: params?.period,
      })}`,
    ),

  getTemplates: () => apiRequest<TemplatesResponse>('/api/templates'),

  downloadTemplate: async (filename: string) => {
    const { blob } = await fetchAuthorizedBlob(
      `/api/templates/download/${encodeURIComponent(filename)}`,
    );
    triggerBlobDownload(blob, filename);
  },

  // Batches
  listBatches: () => apiRequest<BatchOut[]>('/api/batches'),

  createBatch: (payload: { title: string; period_label: string }) =>
    apiRequest<BatchOut>('/api/batches', {
      method: 'POST',
      body: payload,
    }),

  uploadBatchFile: (
    batchId: string,
    file: File,
    declaredDocType: string,
    onProgress?: (pct: number) => void,
  ): Promise<SourceFileOut[]> => {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', `/api/batches/${encodeURIComponent(batchId)}/upload`);
      const headers = buildAuthHeaders();
      for (const [k, v] of Object.entries(headers)) {
        xhr.setRequestHeader(k, v);
      }

      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && onProgress) {
          onProgress(Math.round((ev.loaded / ev.total) * 100));
        }
      };

      xhr.onload = () => {
        let parsed: unknown = null;
        try {
          parsed = xhr.responseText ? JSON.parse(xhr.responseText) : null;
        } catch {
          parsed = null;
        }
        if (xhr.status >= 200 && xhr.status < 300) {
          if (Array.isArray(parsed)) {
            resolve(parsed as SourceFileOut[]);
          } else if (parsed && typeof parsed === 'object') {
            const obj = parsed as Record<string, unknown>;
            if (Array.isArray(obj.files)) {
              resolve(obj.files as SourceFileOut[]);
            } else if (Array.isArray(obj.uploaded)) {
              resolve(obj.uploaded as SourceFileOut[]);
            } else {
              resolve([obj as unknown as SourceFileOut]);
            }
          } else {
            resolve([]);
          }
          return;
        }

        let code = `HTTP_${xhr.status}`;
        let message = xhr.statusText || 'Upload failed';
        if (parsed && typeof parsed === 'object') {
          const obj = parsed as Record<string, unknown>;
          const d = obj.detail;
          if (typeof d === 'object' && d !== null) {
            const det = d as Record<string, unknown>;
            if (typeof det.code === 'string') code = det.code;
            if (typeof det.message === 'string') message = det.message;
          } else if (typeof d === 'string') {
            message = d;
          } else if (typeof obj.message === 'string') {
            message = obj.message;
          }
        }
        reject(new ApiError(xhr.status, code, message, parsed));
      };

      xhr.onerror = () => {
        reject(
          new ApiError(
            0,
            'NETWORK_ERROR',
            'Network error while uploading file. Check size limit (4 MB direct) and connection.',
          ),
        );
      };

      const form = new FormData();
      form.append('files', file);
      form.append('declared_doc_type', declaredDocType);
      xhr.send(form);
    });
  },

  reconcileBatch: (batchId: string) =>
    apiRequest<BatchReconcileResponse>(
      `/api/batches/${encodeURIComponent(batchId)}/reconcile`,
      { method: 'POST' },
    ),

  // Files & Extraction
  submitOcr: (fileId: string, pages: OcrPagePayload[]) =>
    apiRequest<SourceFileOut>(`/api/files/${encodeURIComponent(fileId)}/ocr`, {
      method: 'POST',
      body: { pages },
    }),

  getSpreadsheetPreview: (
    fileId: string,
    params?: { sheet_name?: string; header_row?: number },
  ) =>
    apiRequest<SpreadsheetPreviewResponse>(
      `/api/files/${encodeURIComponent(fileId)}/spreadsheet-preview${buildQuery({
        sheet_name: params?.sheet_name,
        header_row: params?.header_row,
      })}`,
    ),

  saveSpreadsheetMapping: (fileId: string, payload: SpreadsheetMappingRequest) =>
    apiRequest<SourceFileOut>(
      `/api/files/${encodeURIComponent(fileId)}/spreadsheet-map`,
      {
        method: 'POST',
        body: payload,
      },
    ),

  getExtraction: (fileId: string) =>
    apiRequest<ExtractionPayload>(`/api/files/${encodeURIComponent(fileId)}/extraction`),

  updateExtraction: (fileId: string, payload: ExtractionEditRequest) =>
    apiRequest<ExtractionPayload>(
      `/api/files/${encodeURIComponent(fileId)}/extraction`,
      {
        method: 'PUT',
        body: payload,
      },
    ),

  deleteFile: (fileId: string) =>
    apiRequest<{ deleted: boolean }>(`/api/files/${encodeURIComponent(fileId)}`, {
      method: 'DELETE',
    }),

  // Cases & Exceptions
  listCases: async (params: CasesQueryParams): Promise<CasesListResponse> => {
    const query = buildQuery({
      q: params.q,
      reason: params.reason,
      status: params.status,
      severity: params.severity,
      batch_id: params.batch_id,
      date_from: params.date_from,
      date_to: params.date_to,
      min_amount: params.min_amount,
      max_amount: params.max_amount,
      assigned_to: params.assigned_to,
      sort_by: params.sort_by,
      sort_dir: params.sort_dir,
      page: params.page,
      page_size: params.page_size,
    });
    const raw = await apiRequest<CasesListResponse | ExceptionListItem[]>(
      `/api/cases${query}`,
    );
    if (Array.isArray(raw)) {
      return {
        items: raw,
        total: raw.length,
        page: params.page ?? 1,
        page_size: params.page_size ?? (raw.length || 25),
      };
    }
    return raw;
  },

  getCase: (caseId: string) =>
    apiRequest<ExceptionDetailOut>(`/api/cases/${encodeURIComponent(caseId)}`),

  performCaseAction: (caseId: string, payload: CaseActionRequest) =>
    apiRequest<ExceptionDetailOut>(
      `/api/cases/${encodeURIComponent(caseId)}/action`,
      {
        method: 'POST',
        body: payload,
      },
    ),

  attachReceipt: (caseId: string, payload: AttachReceiptRequest) =>
    apiRequest<ExceptionDetailOut>(
      `/api/cases/${encodeURIComponent(caseId)}/attach-receipt`,
      {
        method: 'POST',
        body: payload,
      },
    ),

  rerunCase: (caseId: string, expectedVersion?: number) =>
    apiRequest<ExceptionDetailOut>(
      `/api/cases/${encodeURIComponent(caseId)}/rerun`,
      {
        method: 'POST',
        body: expectedVersion ? { expected_version: expectedVersion } : {},
      },
    ),

  // Suppliers & Aliases
  listSuppliers: () => apiRequest<SupplierOut[]>('/api/suppliers'),

  createSupplier: (payload: {
    name: string;
    gstin?: string | null;
    vendor_code?: string | null;
    default_currency?: string;
    payment_terms_days?: number;
  }) =>
    apiRequest<SupplierOut>('/api/suppliers', {
      method: 'POST',
      body: payload,
    }),

  listAliases: () => apiRequest<VendorAliasOut[]>('/api/aliases'),

  upsertAlias: (payload: {
    supplier_id: string;
    alias_sku: string;
    canonical_sku: string;
    alias_description?: string | null;
    source_unit: string;
    target_unit: string;
    pack_conversion: string;
    status: string;
  }) =>
    apiRequest<VendorAliasOut>('/api/aliases', {
      method: 'POST',
      body: payload,
    }),

  deleteAlias: (aliasId: string) =>
    apiRequest<{ deleted: boolean }>(`/api/aliases/${encodeURIComponent(aliasId)}`, {
      method: 'DELETE',
    }),

  // Reports
  downloadCsvReport: async (params: {
    q?: string;
    status?: string;
    reason?: string;
    batch_id?: string;
  }) => {
    const query = buildQuery(params);
    const { blob, filename } = await fetchAuthorizedBlob(`/api/reports/export.csv${query}`);
    triggerBlobDownload(blob, filename || 'invoiceai-exceptions.csv');
  },

  getReportSummary: (params: {
    q?: string;
    status?: string;
    reason?: string;
    batch_id?: string;
  }) => apiRequest<ReportSummaryResponse>(`/api/reports/summary${buildQuery(params)}`),

  // Settings
  getSettings: () => apiRequest<SettingsBundle>('/api/settings'),

  updatePolicy: (payload: TolerancePolicyUpdate) =>
    apiRequest<TolerancePolicyOut>('/api/settings/policy', {
      method: 'PUT',
      body: payload,
    }),

  updateWorkspace: (payload: { name?: string; retention_days?: number }) =>
    apiRequest<{ id: string; name: string; retention_days: number }>(
      '/api/settings/workspace',
      {
        method: 'PUT',
        body: payload,
      },
    ),

  addMember: (payload: { email: string; role: string }) =>
    apiRequest<{
      id: string;
      user_id: string;
      email: string;
      full_name: string;
      role: string;
    }>('/api/settings/members', {
      method: 'POST',
      body: payload,
    }),

  purgeRetention: (payload?: { batch_id?: string; older_than_days?: number }) =>
    apiRequest<{ deleted_objects: number; deleted_batches: number }>(
      '/api/settings/retention/purge',
      {
        method: 'POST',
        body: payload ?? {},
      },
    ),
};

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
