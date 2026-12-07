import { useEffect, useMemo, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { Gift, Minus, Plus, Receipt, RotateCcw, Search, ShoppingCart, Trash2 } from 'lucide-react'
import { api, isoDate, ksh, per, perMetre, qty } from '../api.js'
import { useAuth } from '../auth.jsx'
import ReceiptModal from '../components/Receipt.jsx'
import { Alert, Button, Card, Field, PageHeader, TierBadge, inputClass } from '../components/ui.jsx'

const METHODS = ['Cash', 'M-Pesa', 'Card', 'Credit']
const PAID_NOW_METHODS = ['Cash', 'M-Pesa', 'Card']
// Phones/tablets: don't pop the keyboard up over the products on page load
const HAS_MOUSE = typeof window !== 'undefined' && window.matchMedia('(pointer: fine)').matches

export default function Sales({ navigate }) {
  const [products, setProducts] = useState([])
  const [customers, setCustomers] = useState([])
  const [query, setQuery] = useState('')
  // [{ product, qty, price }]: qty and price may be '' while being typed; price defaults to the marked price
  const [cart, setCart] = useState([])
  const [customerId, setCustomerId] = useState('')
  const [redeem, setRedeem] = useState('')
  const [method, setMethod] = useState('Cash')
  const [cash, setCash] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [receipt, setReceipt] = useState(null)
  const [draft, setDraft] = useState(false) // receipt shown is a preview; nothing is saved until the sale is recorded
  const [printError, setPrintError] = useState('')
  const [warnings, setWarnings] = useState([])
  // Credit (debt) sales: all on credit, or part paid now; the rest goes to the debtors book
  const [debtors, setDebtors] = useState([])
  const [creditMode, setCreditMode] = useState('full')
  const [paidNow, setPaidNow] = useState('')
  const [paidNowMethod, setPaidNowMethod] = useState('Cash')
  const [debtorId, setDebtorId] = useState('') // '' = new debtor
  const [debtorName, setDebtorName] = useState('')
  const [debtorPhone, setDebtorPhone] = useState('')
  const [dueDate, setDueDate] = useState('')
  const { user } = useAuth()
  const cartRef = useRef(null)

  const load = () => {
    api.products().then(setProducts).catch((e) => setError(e.message))
    api.customers().then(setCustomers).catch((e) => setError(e.message))
    api.debts().then((r) => setDebtors(r.debts.filter((d) => d.kind === 'debtor'))).catch(() => {})
  }
  useEffect(load, [])

  const filtered = useMemo(
    () => products.filter((p) => `${p.name} ${p.category}`.toLowerCase().includes(query.toLowerCase())),
    [products, query],
  )

  const inCart = (id) => Number(cart.find((l) => l.product.id === id)?.qty) || 0
  const qtyOf = (l) => Number(l.qty) || 0
  const priceOf = (l) => (l.price === '' ? 0 : Number(l.price) || 0)
  const round2 = (n) => Math.round(n * 100) / 100

  const add = (p) => {
    setError('')
    if (inCart(p.id) >= p.quantity) return setError(`Only ${qty(p.quantity, p)} of ${p.name} in stock.`)
    setCart((c) =>
      c.some((l) => l.product.id === p.id)
        ? c.map((l) => (l.product.id === p.id ? { ...l, qty: Math.min(qtyOf(l) + 1, p.quantity) } : l))
        : [...c, { product: p, qty: Math.min(1, p.quantity), price: p.selling_price }],
    )
  }
  const updateLine = (id, change) => setCart((c) => c.map((l) => (l.product.id === id ? { ...l, ...change } : l)))
  const remove = (id) => setCart((c) => c.filter((l) => l.product.id !== id))
  // Typing: allow an empty box for a moment (so the number can be replaced); never above the stock
  const typeQty = (l, value) => {
    setError('')
    if (value === '') return updateLine(l.product.id, { qty: '' })
    if (perMetre(l.product)) {
      // metres: whole or half (2.5). Keep what is typed ("2.") until the box is left
      if (!/^\d*\.?\d?$/.test(value)) return
      if (Number(value) > l.product.quantity) {
        setError(`Only ${qty(l.product.quantity, l.product)} of ${l.product.name} in stock.`)
        return updateLine(l.product.id, { qty: l.product.quantity })
      }
      return updateLine(l.product.id, { qty: value })
    }
    const n = Math.floor(Number(value))
    if (!Number.isFinite(n) || n < 0) return
    if (n > l.product.quantity) setError(`Only ${qty(l.product.quantity, l.product)} of ${l.product.name} in stock.`)
    updateLine(l.product.id, { qty: Math.min(n, l.product.quantity) })
  }
  const stepQty = (l, delta) => {
    setError('')
    const n = qtyOf(l) + delta
    if (n <= 0) return remove(l.product.id)
    // metres: going up past the last half metre in stock stops at the stock
    if (perMetre(l.product) && delta > 0 && qtyOf(l) < l.product.quantity && n > l.product.quantity) {
      return updateLine(l.product.id, { qty: l.product.quantity })
    }
    if (n > l.product.quantity) return setError(`Only ${qty(l.product.quantity, l.product)} of ${l.product.name} in stock.`)
    updateLine(l.product.id, { qty: n })
  }
  const typePrice = (l, value) => {
    setError('')
    if (value !== '' && !(Number(value) >= 0)) return
    updateLine(l.product.id, { price: value })
  }

  const subtotal = round2(cart.reduce((n, l) => n + qtyOf(l) * priceOf(l), 0))
  const marked = round2(cart.reduce((n, l) => n + qtyOf(l) * l.product.selling_price, 0))
  const priceEdits = round2(marked - subtotal) // > 0: sold below the marked prices
  // metre products (wire, gas pipe) count as 1 item per line, however many metres
  const items = cart.reduce((n, l) => n + (perMetre(l.product) ? (qtyOf(l) > 0 ? 1 : 0) : qtyOf(l)), 0)
  const halfMetres = (n) => Number.isInteger(n * 2)
  const badLine = cart.some((l) => qtyOf(l) <= 0 || l.price === '' || (perMetre(l.product) && !halfMetres(qtyOf(l))))
  const customer = customers.find((c) => String(c.id) === String(customerId))
  const maxRedeem = customer ? Math.min(customer.points, Math.floor(subtotal)) : 0
  const discount = customer ? Math.min(Number(redeem) || 0, maxRedeem) : 0
  const total = round2(subtotal - discount) // at the prices on the cart lines
  // Amount received: below the total = price agreed with the customer; above it = change (cash only)
  const isCredit = method === 'Credit'
  const received = !isCredit && cash !== ''
  const cashNum = Number(cash) || 0
  const priceCut = received && cashNum > 0 && cashNum < total ? round2(total - cashNum) : 0
  const toPay = round2(total - priceCut)
  const change = method === 'Cash' && received ? round2(Math.max(0, cashNum - total)) : 0
  // Credit: paid now (0 when all on credit) and what is still owed
  const paidNowNum = isCredit && creditMode === 'part' ? round2(Number(paidNow) || 0) : 0
  const owed = isCredit ? round2(toPay - paidNowNum) : 0
  const debtor = debtors.find((d) => String(d.id) === String(debtorId))
  const creditName = debtor ? debtor.name : (debtorName.trim() || customer?.name || '')
  const creditProblem = !isCredit ? ''
    : creditMode === 'part' && !(paidNowNum > 0) ? 'Enter the amount paid now.'
    : creditMode === 'part' && paidNowNum >= toPay ? 'Amount paid now must be less than the total (otherwise it is not a credit sale).'
    : !creditName ? "Choose a debtor or enter the customer's name."
    : ''
  const badAmount = (received && (cashNum <= 0 || (method !== 'Cash' && cashNum > total))) || (isCredit && cart.length > 0 && !!creditProblem)
  const pointsToEarn = customer ? Math.floor(Math.floor(toPay / 100) * customer.multiplier) : 0

  const reset = () => {
    setCart([])
    setCustomerId('')
    setRedeem('')
    setCash('')
    setMethod('Cash')
    setCreditMode('full')
    setPaidNow('')
    setPaidNowMethod('Cash')
    setDebtorId('')
    setDebtorName('')
    setDebtorPhone('')
    setDueDate('')
  }

  // Step 1: show the receipt as a preview. Nothing is recorded yet.
  const review = () => {
    setError('')
    setPrintError('')
    setReceipt({
      receipt_no: '(preview)',
      created_at: new Date().toLocaleString('en-KE'),
      items: cart.map((l) => ({
        product_id: l.product.id, product_name: l.product.name, quantity: qtyOf(l), unit_price: priceOf(l),
        list_price: l.product.selling_price, unit: l.product.unit,
      })),
      subtotal, discount, points_redeemed: discount, total: toPay, price_cut: priceCut, price_edits: priceEdits,
      payment_method: method,
      amount_paid: isCredit ? paidNowNum : received ? cashNum : toPay,
      change_given: change,
      credit_amount: owed,
      debtor_name: isCredit ? creditName : null,
      paid_now_method: isCredit && paidNowNum > 0 ? paidNowMethod : null,
      items_count: items,
      served_by: user.name,
      customer_name: customer?.name,
      points_earned: pointsToEarn,
    })
    setDraft(true)
  }

  // Step 2: recording the sale saves it (and deducts stock). Printing the receipt is optional.
  const recordSale = async (print = false) => {
    setPrintError('')
    setSaving(true)
    try {
      const res = await api.checkout({
        items: cart.map((l) => ({ product_id: l.product.id, quantity: qtyOf(l), unit_price: priceOf(l) })),
        customer_id: customerId || null,
        redeem_points: discount,
        payment_method: method,
        amount_paid: isCredit ? paidNowNum : received ? cashNum : null,
        credit: isCredit ? {
          debt_id: debtorId || null,
          name: debtorId ? null : debtorName.trim() || null,
          phone: debtorId ? null : debtorPhone.trim() || null,
          due_date: dueDate || null,
          paid_now_method: paidNowNum > 0 ? paidNowMethod : null,
        } : undefined,
      })
      // Render the real receipt (with its receipt number) before the print dialog opens
      flushSync(() => {
        setReceipt(res.transaction)
        setDraft(false)
        setSaving(false)
      })
      setWarnings(res.low_stock)
      reset()
      load()
      if (print) window.print()
    } catch (err) {
      setPrintError(err.message)
      setSaving(false)
    }
  }

  const closeReceipt = () => {
    setReceipt(null)
    setDraft(false)
    setPrintError('')
  }

  return (
    <>
      <PageHeader
        title="New Sale"
        subtitle="Add items to the cart, review, then record the sale. Printing the receipt is optional."
        action={<Button variant="ghost" onClick={() => navigate('history')}><Receipt size={16} /> Sales history</Button>}
      />

      {warnings.length > 0 && (
        <div className="mb-4">
          <Alert>
            Low stock after this sale: {warnings.map((p) => `${p.name} (${qty(p.quantity, p)} left)`).join(', ')}.{' '}
            <button className="font-semibold underline" onClick={() => navigate('lowstock')}>Restock</button>
          </Alert>
        </div>
      )}

      <div className="grid gap-6 xl:grid-cols-5">
        {/* Product picker */}
        <Card className="xl:col-span-3">
          <div className="border-b border-slate-100 p-4">
            <div className="relative">
              <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
              <input autoFocus={HAS_MOUSE} className={`${inputClass} pl-9`} placeholder="Search products to add…" value={query} onChange={(e) => setQuery(e.target.value)} />
            </div>
          </div>
          <div className="grid max-h-[50vh] gap-2 xl:max-h-[65vh] overflow-y-auto p-4 sm:grid-cols-2">
            {filtered.map((p) => {
              const left = p.quantity - inCart(p.id)
              return (
                <button
                  key={p.id}
                  onClick={() => add(p)}
                  disabled={left <= 0}
                  className="flex items-center justify-between rounded-xl border border-slate-200 p-3 text-left transition hover:border-emerald-400 hover:bg-emerald-50/40 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-slate-800">{p.name}</p>
                    <p className={`text-xs ${p.low_stock ? 'text-amber-600' : 'text-slate-400'}`}>
                      {left <= 0 ? 'Out of stock' : `${qty(left, p)} in stock`}
                    </p>
                  </div>
                  <div className="ml-2 flex items-center gap-2">
                    <span className="whitespace-nowrap text-sm font-semibold">{ksh(p.selling_price)}{per(p)}</span>
                    {inCart(p.id) > 0 && (
                      <span className="whitespace-nowrap rounded-full bg-emerald-600 px-2 py-0.5 text-xs font-bold text-white">{qty(inCart(p.id), p)}</span>
                    )}
                  </div>
                </button>
              )
            })}
            {filtered.length === 0 && <p className="p-4 text-sm text-slate-500">No products found.</p>}
          </div>
        </Card>

        {/* Cart & checkout */}
        <div ref={cartRef} className="scroll-mt-20 xl:col-span-2">
        <Card className="flex flex-col">
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
            <h2 className="flex items-center gap-2 font-semibold text-slate-900"><ShoppingCart size={18} /> Cart ({items})</h2>
            {cart.length > 0 && <button onClick={reset} className="text-xs font-medium text-slate-500 hover:text-red-600">Clear</button>}
          </div>

          <div className="max-h-72 flex-1 divide-y divide-slate-100 overflow-y-auto">
            {cart.length === 0 && <p className="px-5 py-8 text-center text-sm text-slate-400">Tap a product to add it.</p>}
            {cart.map((l) => {
              const p = l.product
              const edited = l.price !== '' && priceOf(l) !== p.selling_price
              return (
                <div key={p.id} className="px-5 py-2.5">
                  <div className="flex items-center gap-2">
                    <p className="min-w-0 flex-1 truncate text-sm font-medium text-slate-800">{p.name}</p>
                    <span className="text-right text-sm font-semibold">{ksh(qtyOf(l) * priceOf(l))}</span>
                    <button className="p-1 text-slate-400 hover:text-red-600" onClick={() => remove(p.id)} aria-label="Remove"><Trash2 size={14} /></button>
                  </div>
                  <div className="mt-1.5 flex flex-wrap items-center gap-2">
                    <div className="flex items-center rounded-lg border border-slate-200">
                      <button className="p-1.5 hover:bg-slate-50" onClick={() => stepQty(l, -1)} aria-label="Decrease"><Minus size={14} /></button>
                      <input className={`${perMetre(p) ? 'w-12' : 'w-10'} text-center text-sm outline-none`}
                        inputMode={perMetre(p) ? 'decimal' : 'numeric'} aria-label={perMetre(p) ? 'Metres' : 'Quantity'}
                        value={l.qty} onChange={(e) => typeQty(l, e.target.value)}
                        onBlur={() => qtyOf(l) <= 0 ? updateLine(p.id, { qty: Math.min(1, p.quantity) })
                          // metres: round to the nearest half metre (2.3 -> 2.5)
                          : perMetre(p) && updateLine(p.id, { qty: Math.min(Math.max(Math.round(qtyOf(l) * 2) / 2, 0.5), p.quantity) })} />
                      {perMetre(p) && <span className="pr-1 text-xs font-medium text-slate-500">m</span>}
                      {perMetre(p) && (
                        <button className="border-l border-slate-200 px-1.5 py-1 text-xs font-semibold text-slate-600 hover:bg-slate-50"
                          onClick={() => stepQty(l, 0.5)} title="Add half a metre" aria-label="Add half a metre">+½</button>
                      )}
                      <button className="p-1.5 hover:bg-slate-50" onClick={() => stepQty(l, 1)} aria-label="Increase"><Plus size={14} /></button>
                    </div>
                    <span className="text-xs text-slate-400">×</span>
                    <label className={`flex items-center rounded-lg border px-2 ${edited ? 'border-amber-300 bg-amber-50' : 'border-slate-200'}`}>
                      <span className="text-xs text-slate-400">KSh</span>
                      <input type="number" min="0" step="any" inputMode="decimal" aria-label={`Price of ${p.name}`}
                        className="w-20 bg-transparent px-1 py-1 text-right text-sm outline-none"
                        value={l.price} onChange={(e) => typePrice(l, e.target.value)}
                        onBlur={() => l.price === '' && updateLine(p.id, { price: p.selling_price })} />
                      <span className="text-xs text-slate-400">{perMetre(p) ? 'per m' : 'each'}</span>
                    </label>
                    {edited && (
                      <button className="flex items-center gap-1 text-xs text-slate-500 hover:text-slate-800" title="Back to the marked price"
                        onClick={() => updateLine(p.id, { price: p.selling_price })}>
                        <RotateCcw size={12} /> marked {ksh(p.selling_price)}{per(p)}
                      </button>
                    )}
                  </div>
                </div>
              )
            })}
          </div>

          <div className="space-y-3 border-t border-slate-100 p-5">
            <Field label="Loyalty customer (optional)">
              <select className={inputClass} value={customerId} onChange={(e) => { setCustomerId(e.target.value); setRedeem('') }}>
                <option value="">Walk-in customer</option>
                {customers.map((c) => (
                  <option key={c.id} value={c.id}>{c.name} · {c.phone} · {c.points} pts</option>
                ))}
              </select>
            </Field>
            {customer && (
              <div className="rounded-xl border border-emerald-100 bg-emerald-50/50 p-3 text-sm">
                <div className="flex items-center justify-between">
                  <span className="font-medium">{customer.name}</span>
                  <TierBadge tier={customer.tier} />
                </div>
                <p className="mt-1 text-xs text-slate-500">{customer.points} points available (worth {ksh(customer.points)})</p>
                {customer.points > 0 && subtotal > 0 && (
                  <div className="mt-2 flex gap-2">
                    <input type="number" min="0" max={maxRedeem} className={inputClass} placeholder="Points to use" value={redeem} onChange={(e) => setRedeem(e.target.value)} />
                    <Button type="button" variant="ghost" onClick={() => setRedeem(maxRedeem)}>Max</Button>
                  </div>
                )}
              </div>
            )}

            <div>
              <span className="mb-1 block text-sm font-medium text-slate-700">Payment method</span>
              <div className="grid grid-cols-4 gap-1.5">
                {METHODS.map((m) => (
                  <button
                    key={m}
                    onClick={() => setMethod(m)}
                    className={`rounded-lg border px-2 py-1.5 text-xs font-semibold ${method === m ? 'border-emerald-600 bg-emerald-600 text-white' : 'border-slate-200 hover:bg-slate-50'}`}
                  >
                    {m}
                  </button>
                ))}
              </div>
            </div>
            {isCredit ? (
              <div className="space-y-3 rounded-xl border border-amber-200 bg-amber-50/50 p-3">
                <p className="text-sm font-semibold text-amber-900">Sale on credit (debt)</p>
                <div className="grid grid-cols-2 gap-1.5">
                  {[['full', 'Full amount on debt'], ['part', 'Part paid now']].map(([k, label]) => (
                    <button key={k} type="button" onClick={() => setCreditMode(k)}
                      className={`rounded-lg border px-2 py-1.5 text-xs font-semibold ${creditMode === k ? 'border-amber-600 bg-amber-600 text-white' : 'border-slate-200 bg-white hover:bg-slate-50'}`}>
                      {label}
                    </button>
                  ))}
                </div>
                {creditMode === 'part' && (
                  <div className="grid grid-cols-2 gap-2">
                    <Field label="Paid now (KSh)">
                      <input type="number" min="0" inputMode="decimal" className={inputClass} value={paidNow} onChange={(e) => setPaidNow(e.target.value)} />
                    </Field>
                    <Field label="Paid via">
                      <select className={inputClass} value={paidNowMethod} onChange={(e) => setPaidNowMethod(e.target.value)}>
                        {PAID_NOW_METHODS.map((m) => <option key={m}>{m}</option>)}
                      </select>
                    </Field>
                  </div>
                )}
                <Field label="Debtor">
                  <select className={inputClass} value={debtorId} onChange={(e) => setDebtorId(e.target.value)}>
                    <option value="">+ New debtor</option>
                    {debtors.map((d) => (
                      <option key={d.id} value={d.id}>{d.name}{d.phone ? ` · ${d.phone}` : ''} · owes {ksh(d.balance)}</option>
                    ))}
                  </select>
                </Field>
                {!debtorId && (
                  <div className="grid grid-cols-2 gap-2">
                    <Field label="Name">
                      <input className={inputClass} value={debtorName} placeholder={customer?.name || ''} onChange={(e) => setDebtorName(e.target.value)} />
                    </Field>
                    <Field label="Phone (optional)">
                      <input className={inputClass} inputMode="tel" value={debtorPhone} placeholder={customer?.phone || ''} onChange={(e) => setDebtorPhone(e.target.value)} />
                    </Field>
                  </div>
                )}
                <Field label="Pay by (optional)">
                  <input type="date" className={inputClass} value={dueDate} min={isoDate(0)} onChange={(e) => setDueDate(e.target.value)} />
                </Field>
                <p className="text-xs text-slate-500">The amount owed is added to Debtors automatically when the sale is recorded.</p>
              </div>
            ) : (
              <>
                <Field label="Amount received (optional)">
                  <input type="number" min="0" inputMode="decimal" className={inputClass} placeholder={total ? String(total) : ''} value={cash} onChange={(e) => setCash(e.target.value)} />
                </Field>
                <p className="-mt-2 text-xs text-slate-400">Agreed a lower price? Type what the customer actually paid and the sale is recorded at that amount.</p>
              </>
            )}

            <div className="rounded-xl bg-slate-50 p-4 text-sm">
              {priceEdits !== 0 && (
                <div className="flex justify-between text-slate-500"><span>At marked prices</span><span>{ksh(marked)}</span></div>
              )}
              <div className="flex justify-between text-slate-500"><span>Subtotal</span><span>{ksh(subtotal)}</span></div>
              {discount > 0 && <div className="flex justify-between text-slate-500"><span>Points discount</span><span>−{ksh(discount)}</span></div>}
              {priceCut > 0 && (
                <>
                  <div className="flex justify-between text-slate-500"><span>Marked total</span><span>{ksh(total)}</span></div>
                  <div className="flex justify-between font-medium text-amber-700"><span>Agreed price reduction</span><span>−{ksh(priceCut)}</span></div>
                </>
              )}
              <div className="mt-1 flex justify-between text-xl font-bold text-slate-900"><span>Total</span><span>{ksh(toPay)}</span></div>
              {change > 0 && (
                <div className="flex justify-between font-semibold text-emerald-700"><span>Change</span><span>{ksh(change)}</span></div>
              )}
              {isCredit && (
                <>
                  <div className="flex justify-between text-slate-500"><span>Paid now</span><span>{ksh(paidNowNum)}</span></div>
                  <div className="flex justify-between font-semibold text-amber-700"><span>On debt{creditName ? ` (${creditName})` : ''}</span><span>{ksh(owed)}</span></div>
                </>
              )}
              {badAmount && (
                <p className="mt-1 text-xs font-medium text-red-600">
                  {isCredit ? creditProblem : cashNum <= 0 ? 'Amount received must be more than zero.' : `${method} payments can't be more than the total (no change is given).`}
                </p>
              )}
              {customer && (
                <p className="mt-1 flex items-center gap-1 text-xs font-medium text-emerald-700">
                  <Gift size={12} /> Earns {pointsToEarn} points ({customer.multiplier}× {customer.tier} rate)
                </p>
              )}
            </div>

            <Alert>{error}</Alert>
            <Button className="w-full py-3 text-base" disabled={saving || cart.length === 0 || badAmount || badLine} onClick={review}>
              <Receipt size={18} /> {`Checkout · ${ksh(toPay)}`}
            </Button>
          </div>
        </Card>
        </div>
      </div>

      {/* Phones/tablets: the cart sits below the product list, so keep a shortcut to it on screen */}
      {cart.length > 0 && (
        <>
          <div className="h-20 xl:hidden" />
          <button
            onClick={() => cartRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
            className="fixed inset-x-3 bottom-3 z-20 flex items-center justify-between rounded-xl bg-emerald-600 px-4 py-3.5 text-white shadow-lg xl:hidden"
          >
            <span className="flex items-center gap-2 font-semibold"><ShoppingCart size={18} /> View cart ({items})</span>
            <span className="font-bold">{ksh(toPay)}</span>
          </button>
        </>
      )}

      <ReceiptModal tx={receipt} onClose={closeReceipt} draft={draft} onRecord={draft ? recordSale : undefined}
        busy={saving} error={printError}>
        {!draft && <Button className="flex-1" onClick={closeReceipt}>New sale</Button>}
      </ReceiptModal>
    </>
  )
}
