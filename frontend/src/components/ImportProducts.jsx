import { useRef, useState } from 'react'
import { Download, FileSpreadsheet, Upload } from 'lucide-react'
import { api, ksh, qty } from '../api.js'
import { Alert, Button, Card } from './ui.jsx'

const FIELD_LABELS = {
  category: 'Category', selling_price: 'Selling', quantity: 'Stock', reorder_level: 'Reorder at', unit: 'Sold per',
}
const fmt = (field, v, p) => (field.endsWith('price') ? ksh(v) : field === 'quantity' ? qty(v, p) : v)

// Upload an Excel/CSV product list: preview first, then confirm to save.
export default function ImportProducts({ onDone }) {
  const inputRef = useRef(null)
  const [file, setFile] = useState(null)
  const [preview, setPreview] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const choose = async (e) => {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (!f) return
    setFile(f)
    setPreview(null)
    setError('')
    setBusy(true)
    try {
      setPreview(await api.importProducts(f, false))
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const confirm = async () => {
    setBusy(true)
    setError('')
    try {
      const r = await api.importProducts(file, true)
      onDone(`Imported ${file.name}: ${r.created.length} new, ${r.updated.length} updated` +
        (r.errors.length ? `, ${r.errors.length} row(s) skipped.` : '.'))
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const nothingToSave = preview && preview.created.length + preview.updated.length === 0

  return (
    <Card className="mb-6 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 font-semibold text-slate-800"><FileSpreadsheet size={18} /> Import products from Excel</h2>
          <p className="mt-1 max-w-2xl text-sm text-slate-500">
            First row = headings: <b>Product name, Category, Selling price, Quantity, Reorder level, Sold per</b> (category,
            reorder level and sold per are optional; a Brand column is added to the name). Sold per is <b>piece</b> or{' '}
            <b>metre</b>; metre products (wire, gas pipe) can have half metres like 150.5. Products that already exist (same name) get their
            price and stock quantity updated from the file; category, reorder level and sold per change only if the file
            has them (a missing column or empty cell keeps the current value). The <b>Stock list (Excel)</b> download can
            be edited and imported back.
          </p>
        </div>
        <div className="flex gap-2">
          <a href="/api/products/import/template" className="inline-flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
            <Download size={16} /> Template
          </a>
          <input ref={inputRef} type="file" accept=".xlsx,.xlsm,.csv" className="hidden" onChange={choose} />
          <Button onClick={() => inputRef.current.click()} disabled={busy}><Upload size={16} /> Choose file</Button>
        </div>
      </div>

      <div className="mt-3"><Alert>{error}</Alert></div>
      {busy && !preview && <p className="mt-3 text-sm text-slate-500">Reading {file?.name}…</p>}

      {preview && (
        <div className="mt-4 space-y-4">
          <p className="text-sm text-slate-600">
            <b>{file.name}</b>: <span className="text-emerald-700">{preview.created.length} new</span>,{' '}
            <span className="text-sky-700">{preview.updated.length} to update</span>, {preview.unchanged} unchanged
            {preview.errors.length > 0 && <>, <span className="text-red-600">{preview.errors.length} with problems (will be skipped)</span></>}.
            <span className="block text-xs text-slate-400">
              Columns used: {Object.entries(preview.columns).map(([k, v]) => `${k} ← "${v}"`).join(' · ')}
            </span>
          </p>

          {preview.errors.length > 0 && (
            <Section title="Rows with problems" tone="text-red-600">
              {preview.errors.map((e) => (
                <tr key={e.row}><Td>Row {e.row}</Td><Td>{e.name || '—'}</Td><Td className="text-red-600">{e.error}</Td></tr>
              ))}
            </Section>
          )}
          {preview.created.length > 0 && (
            <Section title="New products" tone="text-emerald-700">
              {preview.created.map((p) => (
                <tr key={p.row}>
                  <Td>{p.name}</Td><Td>{p.category}</Td><Td>
                    Sells at {ksh(p.selling_price)}{p.unit === 'metre' ? ' / m' : ''}
                  </Td>
                  <Td>{qty(p.quantity, p)} in stock, reorder at {qty(p.reorder_level, p)}</Td>
                </tr>
              ))}
            </Section>
          )}
          {preview.updated.length > 0 && (
            <Section title="Existing products to update" tone="text-sky-700">
              {preview.updated.map((p) => (
                <tr key={p.row}>
                  <Td>{p.name}</Td>
                  <Td>
                    {Object.entries(p.changes).map(([f, c]) => (
                      <span key={f} className="mr-3 whitespace-nowrap">{FIELD_LABELS[f]}: {fmt(f, c.from, p)} → <b>{fmt(f, c.to, p)}</b></span>
                    ))}
                  </Td>
                </tr>
              ))}
            </Section>
          )}

          <div className="flex gap-2">
            <Button onClick={confirm} disabled={busy || nothingToSave}>
              {busy ? 'Importing…' : nothingToSave ? 'Nothing to import' : `Import ${preview.created.length + preview.updated.length} products`}
            </Button>
            <Button variant="ghost" onClick={() => { setPreview(null); setFile(null) }} disabled={busy}>Cancel</Button>
          </div>
        </div>
      )}
    </Card>
  )
}

function Section({ title, tone, children }) {
  return (
    <div>
      <h3 className={`mb-1 text-sm font-semibold ${tone}`}>{title}</h3>
      <div className="max-h-64 overflow-y-auto rounded-lg border border-slate-100">
        <table className="w-full text-left text-sm"><tbody className="divide-y divide-slate-100">{children}</tbody></table>
      </div>
    </div>
  )
}

const Td = ({ className = '', children }) => <td className={`px-3 py-2 text-slate-700 ${className}`}>{children}</td>
