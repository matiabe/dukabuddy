import { useState } from 'react'
import { Eye, EyeOff, Star } from 'lucide-react'
import { ksh, when } from '../api.js'

// Shop money not yet sent to the boss: goes back to 0 when all of it is sent
export function BossDue({ due, isOwner, onClick }) {
  return (
    <button type="button" onClick={onClick} disabled={!onClick}
      className="mb-6 flex w-full flex-wrap items-center justify-between gap-3 rounded-2xl bg-slate-900 px-5 py-4 text-left text-white">
      <span>
        <span className="block text-sm text-slate-300">{isOwner ? 'Money staff still have to send you' : 'Money to send to the boss now'}</span>
        <span className="block text-3xl font-bold">{ksh(due.amount)}</span>
        <span className="block text-xs text-slate-400">
          {due.last_sent ? `Last payment recorded ${when(due.last_sent)}` : 'No payment recorded yet'} · sales and debtor payments, without unpaid credit
        </span>
      </span>
      {onClick && <span className="text-sm font-medium">{isOwner ? 'View' : 'Record payment'} →</span>}
    </button>
  )
}

export function Card({ className = '', children }) {
  return <div className={`rounded-2xl border border-slate-200 bg-white shadow-sm ${className}`}>{children}</div>
}

export function PageHeader({ title, subtitle, action }) {
  return (
    <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-slate-500">{subtitle}</p>}
      </div>
      {action}
    </div>
  )
}

export function Button({ variant = 'primary', className = '', ...props }) {
  const styles = {
    primary: 'bg-emerald-600 text-white hover:bg-emerald-700 disabled:bg-emerald-300',
    ghost: 'bg-white text-slate-700 border border-slate-200 hover:bg-slate-50',
    danger: 'bg-red-600 text-white hover:bg-red-700 disabled:bg-red-300',
  }
  return (
    <button
      className={`inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold transition ${styles[variant]} ${className}`}
      {...props}
    />
  )
}

export function Field({ label, children }) {
  return (
    <label className="block">
      <span className="mb-1 block text-sm font-medium text-slate-700">{label}</span>
      {children}
    </label>
  )
}

export const inputClass =
  'w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-100'

// Password box with an eye button to show/hide what you typed
export function PasswordInput({ className = '', ...props }) {
  const [show, setShow] = useState(false)
  return (
    <div className="relative">
      <input {...props} type={show ? 'text' : 'password'} className={`${inputClass} pr-10 ${className}`} />
      <button type="button" onClick={() => setShow(!show)} aria-label={show ? 'Hide password' : 'Show password'}
        title={show ? 'Hide password' : 'Show password'}
        className="absolute inset-y-0 right-0 flex items-center px-3 text-slate-400 hover:text-slate-600">
        {show ? <EyeOff size={18} /> : <Eye size={18} />}
      </button>
    </div>
  )
}

export function Alert({ type = 'error', children }) {
  if (!children) return null
  const cls = type === 'error' ? 'bg-red-50 text-red-700 border-red-200' : 'bg-emerald-50 text-emerald-700 border-emerald-200'
  return <div className={`rounded-lg border px-3 py-2 text-sm ${cls}`}>{children}</div>
}

const TIER_STYLES = {
  Gold: 'bg-yellow-100 text-yellow-800',
  Silver: 'bg-slate-200 text-slate-700',
  Bronze: 'bg-orange-100 text-orange-800',
}
export function TierBadge({ tier }) {
  return <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${TIER_STYLES[tier]}`}>{tier}</span>
}

const STATUS_STYLES = {
  Loyal: 'bg-emerald-100 text-emerald-700',
  Regular: 'bg-blue-100 text-blue-700',
  Occasional: 'bg-slate-100 text-slate-600',
  'At risk': 'bg-red-100 text-red-700',
  New: 'bg-violet-100 text-violet-700',
}
export function StatusBadge({ status }) {
  return <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${STATUS_STYLES[status]}`}>{status}</span>
}

export function StockBadge({ product }) {
  if (product.quantity === 0)
    return <span className="rounded-full bg-red-100 px-2.5 py-0.5 text-xs font-semibold text-red-700">Out of stock</span>
  if (product.low_stock)
    return <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-semibold text-amber-700">Low stock</span>
  return <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-semibold text-emerald-700">In stock</span>
}

// 1-5 stars. Read-only by default; pass onChange to let the user pick a rating.
export function StarRating({ value = 0, onChange, size = 16 }) {
  const [hover, setHover] = useState(0)
  const shown = hover || value
  return (
    <span className="inline-flex items-center gap-0.5" onMouseLeave={() => setHover(0)}
      {...(onChange ? {} : { role: 'img', 'aria-label': `${value} out of 5 stars` })}>
      {[1, 2, 3, 4, 5].map((n) => {
        const fill = shown >= n ? 100 : shown > n - 1 ? Math.round((shown - n + 1) * 100) : 0
        const star = (
          <span className="relative inline-block" style={{ width: size, height: size }}>
            <Star size={size} className="absolute inset-0 text-slate-300" />
            <span className="absolute inset-0 overflow-hidden" style={{ width: `${fill}%` }}>
              <Star size={size} className="fill-amber-400 text-amber-400" />
            </span>
          </span>
        )
        return onChange ? (
          <button key={n} type="button" onClick={() => onChange(n)} onMouseEnter={() => setHover(n)}
            className="rounded p-0.5 hover:scale-110" aria-label={`${n} star${n > 1 ? 's' : ''}`}>
            {star}
          </button>
        ) : <span key={n}>{star}</span>
      })}
    </span>
  )
}
