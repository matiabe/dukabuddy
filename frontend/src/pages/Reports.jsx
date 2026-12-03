import { useEffect, useState } from 'react'
import { Eye, FileSpreadsheet, FileText, Mail, Printer, X } from 'lucide-react'
import { api, isoDate, when } from '../api.js'
import { Alert, Button, Card, Field, PageHeader, inputClass } from '../components/ui.jsx'

const pad = (n) => String(n).padStart(2, '0')
const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
// Built fresh every time (not once at app load) so a tab left open overnight still includes today's sales
const presets = () => {
  const today = new Date()
  return [
    { label: 'This month', from: ymd(new Date(today.getFullYear(), today.getMonth(), 1)), to: isoDate(0) },
    { label: 'Last month', from: ymd(new Date(today.getFullYear(), today.getMonth() - 1, 1)), to: ymd(new Date(today.getFullYear(), today.getMonth(), 0)) },
    { label: 'Last 7 days', from: isoDate(-6), to: isoDate(0) },
    { label: 'Last 30 days', from: isoDate(-29), to: isoDate(0) },
  ]
}
const lastMonth = () => presets()[1].from.slice(0, 7)

export default function Reports() {
  const [types, setTypes] = useState([])
  const [type, setType] = useState('sales')
  const [preset, setPreset] = useState('This month') // a preset's dates are recalculated at download time
  const [customFrom, setFrom] = useState('')
  const [customTo, setTo] = useState('')
  const [month, setMonth] = useState(lastMonth)
  const [history, setHistory] = useState([])
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const [sending, setSending] = useState(false)
  const [viewing, setViewing] = useState(null) // report data shown on screen
  const [loadingView, setLoadingView] = useState(false)

  const loadHistory = () => api.monthlyReports().then(setHistory).catch(() => {})
  useEffect(() => {
    api.reportTypes().then(setTypes).catch((e) => setError(e.message))
    loadHistory()
  }, [])

  const PRESETS = presets()
  const active = PRESETS.find((p) => p.label === preset)
  const from = active ? active.from : customFrom
  const to = active ? active.to : customTo
  const pickDate = (setter) => (e) => { setFrom(from); setTo(to); setPreset(null); setter(e.target.value) }

  const isMonthly = type === 'monthly'
  const invalid = !isMonthly && (!from || !to || to < from)
  const query = `type=${type}&` + (isMonthly ? `month=${month}` : `from=${from}&to=${to}`)
  const url = (fmt) => `/api/reports/download?format=${fmt}&${query}`

  const view = async () => {
    setLoadingView(true)
    setError('')
    try {
      setViewing(await api.viewReport(query))
    } catch (e) {
      setError(e.message)
    } finally {
      setLoadingView(false)
    }
  }

  const sendNow = async () => {
    setSending(true)
    setError('')
    setSuccess('')
    try {
      const r = await api.sendMonthly(month)
      if (r.status === 'sent') setSuccess(`Monthly report emailed to ${r.to_addr} with ${r.attachments}.`)
      else setError(`Report generated and saved to the alerts outbox, but not emailed: ${r.error}`)
      loadHistory()
    } catch (e) {
      setError(e.message)
    } finally {
      setSending(false)
    }
  }

  return (
    <>
      <PageHeader title="Reports" subtitle="Download clearly labelled PDF or Excel reports for any period. A monthly report is also emailed to the owner automatically." />

      <div className="grid gap-6 xl:grid-cols-3">
        <Card className="p-5 xl:col-span-2">
          <h2 className="mb-3 font-semibold text-slate-900">1. Choose a report</h2>
          <div className="grid gap-2 sm:grid-cols-2">
            {types.map((t) => (
              <button
                key={t.id}
                onClick={() => setType(t.id)}
                className={`rounded-xl border p-3 text-left transition ${type === t.id ? 'border-emerald-600 bg-emerald-50/60 ring-1 ring-emerald-600' : 'border-slate-200 hover:border-slate-300'}`}
              >
                <p className="text-sm font-semibold text-slate-900">{t.title}</p>
                <p className="text-xs text-slate-500">{t.description}</p>
              </button>
            ))}
          </div>

          <h2 className="mb-3 mt-6 font-semibold text-slate-900">2. Choose the period</h2>
          {isMonthly ? (
            <Field label="Month">
              <input type="month" className={`${inputClass} max-w-xs`} value={month} max={isoDate(0).slice(0, 7)} onChange={(e) => setMonth(e.target.value)} />
            </Field>
          ) : (
            <>
              <div className="mb-3 flex flex-wrap gap-2">
                {PRESETS.map((p) => (
                  <button
                    key={p.label}
                    onClick={() => setPreset(p.label)}
                    className={`rounded-full border px-3 py-1 text-xs font-medium ${preset === p.label ? 'border-slate-900 bg-slate-900 text-white' : 'border-slate-200 text-slate-600 hover:border-slate-400'}`}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
              <div className="grid max-w-md grid-cols-2 gap-3">
                <Field label="From"><input type="date" className={inputClass} value={from} onChange={pickDate(setFrom)} /></Field>
                <Field label="To"><input type="date" className={inputClass} value={to} onChange={pickDate(setTo)} /></Field>
              </div>
              {invalid && <p className="mt-2 text-xs text-red-600">End date must be on or after the start date.</p>}
            </>
          )}

          <h2 className="mb-3 mt-6 font-semibold text-slate-900">3. View or download</h2>
          <div className="flex flex-wrap gap-3">
            <Button onClick={view} disabled={invalid || loadingView} className="bg-slate-900 hover:bg-slate-800 disabled:bg-slate-300">
              <Eye size={16} /> {loadingView ? 'Opening…' : 'View report'}
            </Button>
            <a href={invalid ? undefined : url('pdf')} aria-disabled={invalid}
              className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold text-white ${invalid ? 'pointer-events-none bg-slate-300' : 'bg-red-600 hover:bg-red-700'}`}>
              <FileText size={16} /> Download PDF
            </a>
            <a href={invalid ? undefined : url('xlsx')} aria-disabled={invalid}
              className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold text-white ${invalid ? 'pointer-events-none bg-slate-300' : 'bg-emerald-700 hover:bg-emerald-800'}`}>
              <FileSpreadsheet size={16} /> Download Excel
            </a>
          </div>
          {!viewing && <div className="mt-3"><Alert>{error}</Alert></div>}
          <p className="mt-2 text-xs text-slate-400">View shows the report here without downloading. Files are named like <code>NyamsComm_Sales_Report_2026-10-01_to_2026-10-31.pdf</code></p>
        </Card>

        <Card className="p-5">
          <h2 className="flex items-center gap-2 font-semibold text-slate-900"><Mail size={18} className="text-emerald-600" /> Monthly email report</h2>
          <p className="mt-1 text-sm text-slate-500">
            On the 1st of each month NyamsComm emails last month's full performance report (PDF + Excel) to the owner.
          </p>
          <div className="mt-4 flex items-end gap-2">
            <Field label="Month">
              <input type="month" className={inputClass} value={month} max={isoDate(0).slice(0, 7)} onChange={(e) => setMonth(e.target.value)} />
            </Field>
            <Button onClick={sendNow} disabled={sending || !month}>{sending ? 'Sending…' : 'Email now'}</Button>
          </div>
          <div className="mt-3 space-y-2">
            <Alert>{error}</Alert>
            <Alert type="success">{success}</Alert>
          </div>
          <h3 className="mb-2 mt-5 text-sm font-semibold text-slate-900">Sent reports</h3>
          {history.length === 0 && <p className="text-sm text-slate-500">None yet.</p>}
          <ul className="space-y-2">
            {history.map((h) => (
              <li key={h.id} className="flex items-start justify-between gap-2 text-sm">
                <span>
                  <span className="text-slate-700">{h.subject.replace('Monthly report - ', '')}</span>
                  <span className="block text-xs text-slate-400">{when(h.created_at)} · {h.to_addr || 'no recipient'}</span>
                </span>
                <span className={`whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-semibold ${h.status === 'sent' ? 'bg-emerald-100 text-emerald-700' : h.status === 'failed' ? 'bg-red-100 text-red-700' : 'bg-slate-100 text-slate-600'}`}>
                  {h.status === 'logged' ? 'In outbox' : h.status}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      </div>

      {viewing && <ReportViewer rep={viewing} onClose={() => setViewing(null)} pdfUrl={url('pdf')} xlsxUrl={url('xlsx')} />}
    </>
  )
}

// The report on screen: same figures and tables as the PDF / Excel file
function ReportViewer({ rep, onClose, pdfUrl, xlsxUrl }) {
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  const right = (kind) => (['money', 'int', 'pct'].includes(kind) ? 'text-right' : 'text-left')
  return (
    <div className="report-modal fixed inset-0 z-50 flex items-stretch justify-center bg-slate-900/50 p-2 sm:p-6" onClick={onClose}>
      <div className="report-box flex w-full max-w-6xl flex-col overflow-hidden rounded-2xl bg-white shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="no-print flex flex-wrap items-center gap-2 border-b border-slate-200 bg-emerald-600 px-4 py-3 text-white">
          <div className="min-w-0 flex-1">
            <p className="truncate font-semibold">{rep.title}</p>
            <p className="truncate text-xs text-emerald-50">{rep.shop} · {rep.period} · generated {rep.generated}</p>
          </div>
          <a href={pdfUrl} className="inline-flex items-center gap-1 rounded-lg bg-white/15 px-3 py-1.5 text-xs font-semibold hover:bg-white/25"><FileText size={14} /> PDF</a>
          <a href={xlsxUrl} className="inline-flex items-center gap-1 rounded-lg bg-white/15 px-3 py-1.5 text-xs font-semibold hover:bg-white/25"><FileSpreadsheet size={14} /> Excel</a>
          <button onClick={() => window.print()} className="inline-flex items-center gap-1 rounded-lg bg-white/15 px-3 py-1.5 text-xs font-semibold hover:bg-white/25"><Printer size={14} /> Print</button>
          <button onClick={onClose} aria-label="Close" className="rounded-lg p-1.5 hover:bg-white/20"><X size={18} /></button>
        </div>
        <div className="print-report flex-1 overflow-y-auto p-4 sm:p-6">
          <h2 className="text-xl font-bold text-slate-900">{rep.title}</h2>
          <p className="mb-4 text-sm text-slate-500">Period: {rep.period}</p>
          {rep.groups.map((g) => (
            <section key={g.name} className="mb-8">
              {rep.groups.length > 1 && <h3 className="mb-3 text-lg font-semibold text-emerald-700">{g.name}</h3>}
              <div className="mb-5 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
                {g.kpis.map((k) => (
                  <div key={k.label} className="rounded-xl bg-slate-100 px-3 py-2">
                    <p className="text-xs text-slate-500">{k.label}</p>
                    <p className="text-base font-bold text-slate-900">{k.value}</p>
                  </div>
                ))}
              </div>
              {g.sections.map((sec) => (
                <div key={sec.title} className="mb-6">
                  <h4 className="mb-2 text-sm font-semibold text-slate-900">{sec.title} ({sec.rows.length})</h4>
                  {sec.rows.length === 0 ? (
                    <p className="text-sm italic text-slate-500">{sec.note || 'Nothing in this period.'}</p>
                  ) : (
                    <div className="overflow-x-auto rounded-lg border border-slate-200">
                      <table className="w-full text-sm">
                        <thead className="bg-slate-800 text-xs text-white">
                          <tr>{sec.columns.map((c) => <th key={c.name} className={`whitespace-nowrap px-3 py-2 font-semibold ${right(c.kind)}`}>{c.name}</th>)}</tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100">
                          {sec.rows.map((r, i) => (
                            <tr key={i} className="even:bg-slate-50">
                              {r.map((v, j) => <td key={j} className={`px-3 py-1.5 ${right(sec.columns[j].kind)} ${right(sec.columns[j].kind) === 'text-right' ? 'whitespace-nowrap' : ''}`}>{v}</td>)}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              ))}
            </section>
          ))}
        </div>
      </div>
    </div>
  )
}
