import React, { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowRight, Building2, Link2, Plus, Trash2 } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api, ApiError } from '../lib/api';
import { formatIstDateTime } from '../lib/format';
import { EmptyPanel, ErrorPanel, LoadingPanel } from '../components/UiStates';

export function SuppliersPage() {
  const { mode, activeOrganization, openAuthModal, enterSampleMode } = useAuth();
  const queryClient = useQueryClient();

  // New Supplier form
  const [supName, setSupName] = useState('');
  const [supGstin, setSupGstin] = useState('');
  const [supCode, setSupCode] = useState('');
  const [supCurrency, setSupCurrency] = useState('INR');
  const [supTerms, setSupTerms] = useState('30');
  const [savingSupplier, setSavingSupplier] = useState(false);
  const [supError, setSupError] = useState<string | null>(null);

  // New / Upsert Alias form
  const [aliasSupplierId, setAliasSupplierId] = useState('');
  const [aliasSku, setAliasSku] = useState('');
  const [canonicalSku, setCanonicalSku] = useState('');
  const [aliasDesc, setAliasDesc] = useState('');
  const [sourceUnit, setSourceUnit] = useState('PCS');
  const [targetUnit, setTargetUnit] = useState('PCS');
  const [packConv, setPackConv] = useState('1');
  const [aliasStatus, setAliasStatus] = useState('APPROVED');
  const [savingAlias, setSavingAlias] = useState(false);
  const [aliasError, setAliasError] = useState<string | null>(null);

  const suppliersQuery = useQuery({
    queryKey: ['suppliers', mode, activeOrganization?.id],
    queryFn: () => api.listSuppliers(),
    enabled: mode !== 'anonymous',
  });

  const aliasesQuery = useQuery({
    queryKey: ['aliases', mode, activeOrganization?.id],
    queryFn: () => api.listAliases(),
    enabled: mode !== 'anonymous',
  });

  if (mode === 'anonymous') {
    return (
      <EmptyPanel
        title="Sign in or launch sample mode to manage suppliers & SKU aliases"
        description="Configure approved supplier directories, GSTINs, and unit-pack conversion rules (e.g., 1 CTN = 10 PCS) per workspace."
        actions={
          <>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => openAuthModal('signin')}
            >
              Sign in / Create workspace
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => enterSampleMode()}
            >
              Explore sample batch
            </button>
          </>
        }
      />
    );
  }

  const handleAddSupplier = async (e: React.FormEvent) => {
    e.preventDefault();
    setSupError(null);
    setSavingSupplier(true);
    try {
      await api.createSupplier({
        name: supName.trim(),
        gstin: supGstin.trim() || null,
        vendor_code: supCode.trim() || null,
        default_currency: supCurrency,
        payment_terms_days: Number(supTerms) || 30,
      });
      setSupName('');
      setSupGstin('');
      setSupCode('');
      await queryClient.invalidateQueries({ queryKey: ['suppliers'] });
    } catch (err) {
      setSupError(err instanceof ApiError ? err.message : 'Unable to add supplier.');
    } finally {
      setSavingSupplier(false);
    }
  };

  const handleUpsertAlias = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetSupplier = aliasSupplierId || suppliersQuery.data?.[0]?.id || '';
    if (!targetSupplier) {
      setAliasError('Add or select a supplier first.');
      return;
    }
    setAliasError(null);
    setSavingAlias(true);
    try {
      await api.upsertAlias({
        supplier_id: targetSupplier,
        alias_sku: aliasSku.trim(),
        canonical_sku: canonicalSku.trim(),
        alias_description: aliasDesc.trim() || null,
        source_unit: sourceUnit.trim() || 'PCS',
        target_unit: targetUnit.trim() || 'PCS',
        pack_conversion: packConv.trim() || '1',
        status: aliasStatus,
      });
      setAliasSku('');
      setCanonicalSku('');
      setAliasDesc('');
      setPackConv('1');
      await queryClient.invalidateQueries({ queryKey: ['aliases'] });
    } catch (err) {
      setAliasError(err instanceof ApiError ? err.message : 'Unable to save vendor SKU alias.');
    } finally {
      setSavingAlias(false);
    }
  };

  const handleDeleteAlias = async (id: string) => {
    try {
      await api.deleteAlias(id);
      await queryClient.invalidateQueries({ queryKey: ['aliases'] });
    } catch (err) {
      setAliasError(err instanceof ApiError ? err.message : 'Unable to delete alias.');
    }
  };

  const suppliers = suppliersQuery.data ?? [];
  const aliases = aliasesQuery.data ?? [];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
      <div className="page-header" style={{ marginBottom: 0 }}>
        <div>
          <h1 className="page-title">Suppliers & Approved SKU Aliases</h1>
          <p className="page-subtitle">
            Manage supplier master records, GSTINs, and verified supplier-SKU / pack-unit
            conversion rules.
          </p>
        </div>
      </div>

      {/* Suppliers Directory & Add Supplier */}
      <section className="card card-padded" style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <Building2 size={18} color="var(--accent-indigo)" />
          <h2 style={{ fontSize: '16px', fontWeight: 700 }}>
            Supplier Directory ({suppliers.length})
          </h2>
        </div>

        <form
          onSubmit={handleAddSupplier}
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))',
            gap: '10px',
            alignItems: 'end',
            padding: '12px',
            borderRadius: 'var(--radius-md)',
            background: 'var(--bg-surface-muted)',
            border: '1px solid var(--border-slate)',
          }}
        >
          <div className="field">
            <label className="field-label" htmlFor="sup-name">
              Supplier Name
            </label>
            <input
              id="sup-name"
              className="input"
              required
              minLength={2}
              value={supName}
              onChange={(e) => setSupName(e.target.value)}
              placeholder="Apex Fasteners India Pvt Ltd"
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="sup-gstin">
              GSTIN
            </label>
            <input
              id="sup-gstin"
              className="input mono"
              value={supGstin}
              onChange={(e) => setSupGstin(e.target.value.toUpperCase())}
              placeholder="27AABCA1234D1Z5"
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="sup-code">
              Vendor Code
            </label>
            <input
              id="sup-code"
              className="input mono"
              value={supCode}
              onChange={(e) => setSupCode(e.target.value)}
              placeholder="VND-104"
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="sup-currency">
              Currency
            </label>
            <select
              id="sup-currency"
              className="select"
              value={supCurrency}
              onChange={(e) => setSupCurrency(e.target.value)}
            >
              <option value="INR">INR</option>
              <option value="USD">USD</option>
              <option value="EUR">EUR</option>
            </select>
          </div>
          <div className="field">
            <label className="field-label" htmlFor="sup-terms">
              Terms (Days)
            </label>
            <input
              id="sup-terms"
              type="number"
              className="input tabular-nums"
              value={supTerms}
              onChange={(e) => setSupTerms(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={savingSupplier}>
            <Plus size={15} />
            {savingSupplier ? 'Adding...' : 'Add Supplier'}
          </button>
        </form>

        {supError && (
          <div className="banner banner-critical" role="alert">
            <span>{supError}</span>
          </div>
        )}

        {suppliersQuery.isLoading && <LoadingPanel label="Loading suppliers..." />}
        {suppliersQuery.error && (
          <ErrorPanel
            message={(suppliersQuery.error as Error).message}
            onRetry={() => suppliersQuery.refetch()}
          />
        )}

        {suppliers.length > 0 && (
          <div className="card" style={{ overflow: 'hidden' }}>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Supplier Name</th>
                    <th>GSTIN</th>
                    <th>Vendor Code</th>
                    <th>Currency</th>
                    <th className="num">Terms</th>
                    <th>Created (IST)</th>
                  </tr>
                </thead>
                <tbody>
                  {suppliers.map((s) => (
                    <tr key={s.id}>
                      <td style={{ fontWeight: 600 }}>{s.name}</td>
                      <td className="mono">{s.gstin || '—'}</td>
                      <td className="mono">{s.vendor_code || '—'}</td>
                      <td>{s.default_currency}</td>
                      <td className="num">{s.payment_terms_days} days</td>
                      <td style={{ fontSize: '12px', color: 'var(--ink-secondary)' }}>
                        {formatIstDateTime(s.created_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>

      {/* Approved Vendor SKU Alias Manager */}
      <section className="card card-padded" style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <Link2 size={18} color="var(--accent-indigo)" />
          <div>
            <h2 style={{ fontSize: '16px', fontWeight: 700 }}>
              Vendor SKU & Unit Conversion Aliases ({aliases.length})
            </h2>
            <p style={{ fontSize: '12.5px', color: 'var(--ink-secondary)' }}>
              The reconciliation engine only applies unit conversions (e.g.,{' '}
              <code>1 CTN → 10 PCS</code>) or supplier SKU mappings explicitly approved here.
            </p>
          </div>
        </div>

        <form
          onSubmit={handleUpsertAlias}
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))',
            gap: '10px',
            alignItems: 'end',
            padding: '12px',
            borderRadius: 'var(--radius-md)',
            background: 'var(--bg-surface-muted)',
            border: '1px solid var(--border-slate)',
          }}
        >
          <div className="field">
            <label className="field-label" htmlFor="alias-sup">
              Supplier
            </label>
            <select
              id="alias-sup"
              className="select"
              value={aliasSupplierId || suppliers[0]?.id || ''}
              onChange={(e) => setAliasSupplierId(e.target.value)}
            >
              {suppliers.length === 0 && <option value="">Add a supplier first</option>}
              {suppliers.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label className="field-label" htmlFor="alias-sku">
              Supplier Invoice SKU
            </label>
            <input
              id="alias-sku"
              className="input mono"
              required
              value={aliasSku}
              onChange={(e) => setAliasSku(e.target.value)}
              placeholder="VND-HEX-M10-SS"
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="canon-sku">
              Canonical PO SKU
            </label>
            <input
              id="canon-sku"
              className="input mono"
              required
              value={canonicalSku}
              onChange={(e) => setCanonicalSku(e.target.value)}
              placeholder="FAST-M10-304"
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="src-unit">
              Source Unit
            </label>
            <input
              id="src-unit"
              className="input"
              required
              value={sourceUnit}
              onChange={(e) => setSourceUnit(e.target.value.toUpperCase())}
              placeholder="CTN"
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="tgt-unit">
              Target PO Unit
            </label>
            <input
              id="tgt-unit"
              className="input"
              required
              value={targetUnit}
              onChange={(e) => setTargetUnit(e.target.value.toUpperCase())}
              placeholder="PCS"
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="pack-conv">
              Pack Factor
            </label>
            <input
              id="pack-conv"
              type="number"
              step="0.0001"
              min="0.0001"
              className="input tabular-nums"
              required
              value={packConv}
              onChange={(e) => setPackConv(e.target.value)}
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="alias-status">
              Status
            </label>
            <select
              id="alias-status"
              className="select"
              value={aliasStatus}
              onChange={(e) => setAliasStatus(e.target.value)}
            >
              <option value="APPROVED">APPROVED</option>
              <option value="SUGGESTED">SUGGESTED</option>
              <option value="REJECTED">REJECTED</option>
            </select>
          </div>

          <button type="submit" className="btn btn-primary" disabled={savingAlias}>
            <Plus size={15} />
            {savingAlias ? 'Saving...' : 'Save Alias'}
          </button>
        </form>

        {aliasError && (
          <div className="banner banner-critical" role="alert">
            <span>{aliasError}</span>
          </div>
        )}

        {aliasesQuery.isLoading && <LoadingPanel label="Loading vendor SKU aliases..." />}

        {aliases.length > 0 ? (
          <div className="card" style={{ overflow: 'hidden' }}>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Supplier</th>
                    <th>Invoice SKU</th>
                    <th>Canonical PO SKU</th>
                    <th>Unit & Pack Conversion</th>
                    <th>Status</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {aliases.map((a) => (
                    <tr key={a.id}>
                      <td style={{ fontWeight: 600 }}>{a.supplier_name}</td>
                      <td className="mono">{a.alias_sku}</td>
                      <td className="mono">{a.canonical_sku}</td>
                      <td>
                        <span className="tabular-nums" style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
                          <span>1 {a.source_unit}</span>
                          <ArrowRight size={13} />
                          <strong>
                            {a.pack_conversion} {a.target_unit}
                          </strong>
                        </span>
                      </td>
                      <td>
                        <span
                          className={`badge ${
                            a.status === 'APPROVED'
                              ? 'badge-success'
                              : a.status === 'REJECTED'
                                ? 'badge-critical'
                                : 'badge-warning'
                          }`}
                        >
                          {a.status}
                        </span>
                      </td>
                      <td>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          aria-label={`Delete alias ${a.alias_sku}`}
                          onClick={() => void handleDeleteAlias(a.id)}
                        >
                          <Trash2 size={14} />
                          Delete
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : (
          !aliasesQuery.isLoading && (
            <p style={{ fontSize: '13px', color: 'var(--ink-secondary)' }}>
              No vendor SKU aliases configured yet. Add an alias above whenever a supplier uses a
              vendor part number or carton pack factor.
            </p>
          )
        )}
      </section>
    </div>
  );
}
