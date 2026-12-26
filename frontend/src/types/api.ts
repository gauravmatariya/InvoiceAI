export type DocType =
  | 'INVOICE'
  | 'PO'
  | 'GRN'
  | 'CREDIT_NOTE'
  | 'RETURN'
  | 'CANCELLED'
  | 'AUTO';

export type CaseStatus =
  | 'MATCHED'
  | 'NEEDS_REVIEW'
  | 'IN_REVIEW'
  | 'ON_HOLD'
  | 'RESOLVED_OVERRIDE'
  | 'STALE'
  | 'DUPLICATE';

export type Severity = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW' | 'NONE';

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
}

export interface OrganizationOut {
  id: string;
  name: string;
  slug: string;
  base_currency: string;
  timezone: string;
  retention_days: number;
  is_sample: boolean;
  role: 'ADMIN' | 'REVIEWER' | 'VIEWER' | string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: UserProfile;
  organizations: OrganizationOut[];
  active_organization_id: string;
}

export interface SampleSessionResponse {
  sample_session_id: string;
  organization: OrganizationOut;
  batch_id?: string;
  message?: string;
}

export interface RegisterRequest {
  email: string;
  password: string;
  full_name: string;
  workspace_name: string;
  base_currency?: string;
  rounding_mode?: 'HALF_UP' | 'HALF_EVEN';
  amount_rounding_tolerance?: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface SourcePointer {
  source_file_id: string | null;
  filename: string | null;
  doc_type: string | null;
  page: number | null;
  sheet: string | null;
  row: number | null;
  bbox: {
    x0: number;
    y0: number;
    x1: number;
    y1: number;
    page?: number;
  } | null;
}

export interface LineCandidateSuggestion {
  purchase_order_line_id: string;
  sku_norm: string;
  description: string;
  score: number;
  method: 'exact' | 'alias' | 'tfidf_char_ngram' | string;
  evidence: string[];
  attribute_compatible: boolean;
}

export interface ReconciledLineResult {
  invoice_line_id: string;
  line_number: number;
  sku_raw: string | null;
  sku_norm: string | null;
  description_raw: string | null;
  unit_raw: string | null;
  unit_norm: string | null;
  matched_po_line_id: string | null;
  matched_po_sku: string | null;
  matched_via: string | null;
  alias_label: string | null;
  ordered_qty: string | null;
  accepted_qty: string | null;
  previously_billed_qty: string | null;
  current_billed_qty: string | null;
  available_qty: string | null;
  supported_qty: string | null;
  unsupported_qty: string | null;
  expected_rate: string | null;
  actual_rate: string | null;
  tax_amount: string | null;
  qty_exposure: string;
  rate_exposure: string;
  favourable_rate_diff: string;
  line_known_exposure: string;
  exposure_unknown: boolean;
  unknown_reason: string | null;
  reason_codes: string[];
  explanation: string;
  suggested_next_step: string;
  invoice_source: SourcePointer | null;
  po_source: SourcePointer | null;
  grn_sources: SourcePointer[];
  sku_candidates: LineCandidateSuggestion[];
}

export interface DecisionOut {
  id: string;
  action: string;
  previous_status: string | null;
  new_status: string;
  actor_label: string;
  reason: string;
  match_run_id: string | null;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export interface SourceFileOut {
  id: string;
  batch_id: string;
  filename: string;
  declared_doc_type: string;
  detected_doc_type: string | null;
  mime_type: string;
  size_bytes: number;
  sha256_checksum: string;
  status: string;
  error_code: string | null;
  error_message: string | null;
  page_count: number;
  extraction_method: string | null;
  overall_confidence: number | null;
  file_deleted_at: string | null;
  created_at: string;
  preview_available: boolean;
}

export interface ExceptionListItem {
  id: string;
  invoice_id: string;
  batch_id: string | null;
  invoice_number: string;
  supplier_id: string | null;
  supplier_name: string;
  po_number: string | null;
  doc_date: string | null;
  currency: string;
  billed_amount: string | null;
  known_exposure_amount: string;
  favourable_variance_amount: string;
  exposure_unknown: boolean;
  primary_reason_code: string;
  reason_codes: string[];
  status: CaseStatus | string;
  severity: Severity | string;
  is_stale: boolean;
  assigned_to_user_id: string | null;
  assigned_to_name: string | null;
  version: number;
  updated_at: string;
  summary_explanation: string;
}

export interface AuditTrailEntry {
  id?: string;
  entity_type?: string;
  event_type?: string;
  actor_label?: string;
  reason?: string;
  created_at?: string;
  previous_value_json?: Record<string, unknown> | null;
  new_value_json?: Record<string, unknown> | null;
}

export interface ExceptionDetailOut extends ExceptionListItem {
  financial_year: string | null;
  duplicate_status: string;
  duplicate_of_invoice_id: string | null;
  unknown_reasons: string[];
  resolution_reason: string | null;
  clarification_draft: string | null;
  lines: ReconciledLineResult[];
  decisions: DecisionOut[];
  source_files: SourceFileOut[];
  header_extraction: Record<string, unknown>;
  audit_trail: AuditTrailEntry[];
  latest_match_run_id: string;
  policy_version: number;
}

export interface CaseActionRequest {
  action: 'ASSIGN' | 'HOLD' | 'REQUEST_CLARIFICATION' | 'RESOLVE_OVERRIDE' | 'REOPEN';
  expected_version: number;
  reason: string;
  assigned_to_user_id?: string | null;
  clarification_draft?: string | null;
}

export interface AttachReceiptRequest {
  grn_number: string;
  po_number?: string;
  sku?: string;
  quantity: string;
  unit?: string;
  event_type?: 'ACCEPTED' | 'REJECTED' | 'RETURNED';
  event_date?: string;
  expected_version?: number;
}

export interface ReasonBreakdownItem {
  reason: string;
  count: number;
  amount: string;
}

export interface OverviewMetrics {
  unique_invoices_processed: number;
  invoices_needing_review: number;
  confirmed_matched_invoices: number;
  human_override_invoices: number;
  known_amount_under_review: string;
  unknown_exposure_count: number;
  reason_breakdown: ReasonBreakdownItem[];
  currency: string;
}

export interface TemplateFileItem {
  name: string;
  kind: 'template' | 'synthetic_fixture' | string;
  size_bytes: number;
}

export interface FieldDictionaryItem {
  field: string;
  required_for: string[];
  example: string;
  notes: string;
}

export interface TemplatesResponse {
  templates: TemplateFileItem[];
  synthetic_fixtures: TemplateFileItem[];
  field_dictionary: FieldDictionaryItem[];
}

export interface BatchOut {
  id: string;
  title: string;
  period_label: string;
  status: string;
  is_sample: boolean;
  policy_version: number;
  created_at: string;
  updated_at: string;
  file_counts: Record<string, number>;
  files?: SourceFileOut[];
}

export interface BatchReconcileResponse {
  batch_id: string;
  match_run_id?: string;
  status: string;
  processed_invoices?: number;
  exceptions_count?: number;
  matched_count?: number;
  summary?: Record<string, unknown>;
}

export interface ExtractionLineEdit {
  line_number: number;
  sku_raw?: string | null;
  description_raw?: string | null;
  quantity?: string | number | null;
  unit_raw?: string | null;
  unit_price?: string | number | null;
  discount_amount?: string | number | null;
  tax_amount?: string | number | null;
  line_total?: string | number | null;
  source_page?: number | null;
  source_row?: number | null;
  source_sheet?: string | null;
  source_bbox_json?: Record<string, unknown> | null;
  confidence?: number | null;
  needs_confirmation?: boolean;
}

export interface ExtractionPayload {
  source_file: SourceFileOut;
  version_number?: number;
  header: {
    doc_type?: string | null;
    raw_supplier_name?: string | null;
    raw_gstin?: string | null;
    doc_number_raw?: string | null;
    doc_date_raw?: string | null;
    doc_date_iso?: string | null;
    po_reference_raw?: string | null;
    currency?: string | null;
    subtotal?: string | null;
    discount_amount?: string | null;
    cgst_amount?: string | null;
    sgst_amount?: string | null;
    igst_amount?: string | null;
    other_charges?: string | null;
    stated_tax_total?: string | null;
    grand_total?: string | null;
    weak_ocr?: boolean;
  };
  lines: ExtractionLineEdit[];
}

export interface ExtractionEditRequest {
  doc_type?: string | null;
  raw_supplier_name?: string | null;
  raw_gstin?: string | null;
  doc_number_raw?: string | null;
  doc_date_raw?: string | null;
  doc_date_iso?: string | null;
  po_reference_raw?: string | null;
  currency?: string | null;
  subtotal?: string | number | null;
  discount_amount?: string | number | null;
  cgst_amount?: string | number | null;
  sgst_amount?: string | number | null;
  igst_amount?: string | number | null;
  other_charges?: string | number | null;
  stated_tax_total?: string | number | null;
  grand_total?: string | number | null;
  weak_ocr_confirmed: boolean;
  edit_reason: string;
  lines: ExtractionLineEdit[];
}

export interface SpreadsheetPreviewResponse {
  source_file_id: string;
  filename: string;
  sheets: string[];
  active_sheet: string;
  header_row: number;
  headers: string[];
  rows: Array<Record<string, string>>;
  raw_rows?: string[][];
  suggested_doc_type?: string;
  suggested_map?: Record<string, string>;
  warnings: string[];
  saved_mappings?: Array<{
    id: string;
    name: string;
    doc_type: string;
    sheet_name: string | null;
    header_row: number;
    column_map_json: Record<string, string>;
    supplier_id?: string | null;
  }>;
}

export interface SpreadsheetMappingRequest {
  sheet_name: string;
  header_row: number;
  doc_type: string;
  column_map: Record<string, string>;
  save_mapping_name?: string | null;
  supplier_id?: string | null;
}

export interface OcrWordPayload {
  text: string;
  confidence: number;
  bbox: { x0: number; y0: number; x1: number; y1: number };
}

export interface OcrPagePayload {
  page: number;
  width: number;
  height: number;
  text: string;
  confidence: number;
  words: OcrWordPayload[];
}

export interface SupplierOut {
  id: string;
  name: string;
  gstin: string | null;
  vendor_code: string | null;
  default_currency: string;
  payment_terms_days: number;
  created_at: string;
}

export interface VendorAliasOut {
  id: string;
  supplier_id: string;
  supplier_name: string;
  alias_sku: string;
  canonical_sku: string;
  alias_description?: string | null;
  source_unit: string;
  target_unit: string;
  pack_conversion: string;
  status: 'APPROVED' | 'SUGGESTED' | 'REJECTED' | string;
  created_at?: string;
}

export interface TolerancePolicyOut {
  id: string;
  version: number;
  is_active: boolean;
  name: string;
  qty_tolerance_pct: string;
  price_tolerance_pct: string;
  amount_rounding_tolerance: string;
  rounding_mode: 'HALF_UP' | 'HALF_EVEN' | string;
  require_po_for_clearance: boolean;
  require_grn_for_clearance: boolean;
  created_at: string;
}

export interface TolerancePolicyUpdate {
  name?: string | null;
  qty_tolerance_pct: string;
  price_tolerance_pct: string;
  amount_rounding_tolerance: string;
  rounding_mode: 'HALF_UP' | 'HALF_EVEN' | string;
  require_po_for_clearance: boolean;
  require_grn_for_clearance: boolean;
}

export interface WorkspaceMemberOut {
  id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: 'ADMIN' | 'REVIEWER' | 'VIEWER' | string;
  created_at: string;
}

export interface SettingsBundle {
  workspace: {
    id: string;
    name: string;
    base_currency: string;
    timezone: string;
    retention_days: number;
    is_sample: boolean;
    role: string;
  };
  active_policy: TolerancePolicyOut | null;
  members: WorkspaceMemberOut[];
  privacy_disclosure: {
    ocr_processing: string;
    pdf_and_matching: string;
    llm_default: string;
    deletion_policy: string;
  };
}

export interface ReportSummaryResponse {
  workspace_name: string;
  currency: string;
  generated_at_ist: string;
  scope: {
    batch_id: string;
    status: string;
    reason: string;
    search: string;
  };
  definitions: {
    total_billed: string;
    known_amount_under_review: string;
    favourable_variance: string;
  };
  totals: {
    total_billed: string;
    known_amount_under_review: string;
    favourable_variance: string;
    case_count: number;
  };
  items: Array<{
    case_id: string;
    invoice_number: string;
    supplier_name: string;
    po_number: string;
    billed_amount: string | null;
    known_exposure_amount: string;
    exposure_unknown: boolean;
    status: string;
    primary_reason_code: string;
    summary_explanation: string;
    resolution_reason: string | null;
    lines: ReconciledLineResult[];
    updated_at: string;
  }>;
}

export interface CasesQueryParams {
  q?: string;
  reason?: string;
  status?: string;
  severity?: string;
  batch_id?: string;
  date_from?: string;
  date_to?: string;
  min_amount?: string;
  max_amount?: string;
  assigned_to?: string;
  sort_by?: string;
  sort_dir?: 'asc' | 'desc';
  page?: number;
  page_size?: number;
}

export interface CasesListResponse {
  items: ExceptionListItem[];
  total: number;
  page: number;
  page_size: number;
}
