async function request(path, options = {}) {
  const res = await fetch(`/api${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  })
  return handle(res)
}

// A 401 means the session ended (logged out, password changed, account switched off): go back to the login screen
async function handle(res) {
  const data = await res.json().catch(() => ({}))
  if (res.status === 401 && data.login_required) window.dispatchEvent(new Event('dukabuddy:logged-out'))
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`)
  return data
}

async function upload(path, file) {
  const form = new FormData()
  form.append('file', file)
  return handle(await fetch(`/api${path}`, { method: 'POST', body: form }))
}

export const api = {
  me: () => request('/auth/me'),
  login: (username, password) => request('/auth/login', { method: 'POST', body: { username, password } }),
  setup: (owner) => request('/auth/setup', { method: 'POST', body: owner }),
  logout: () => request('/auth/logout', { method: 'POST' }),
  changePassword: (current_password, new_password) =>
    request('/auth/password', { method: 'POST', body: { current_password, new_password } }),
  forgotPassword: (username) => request('/auth/forgot', { method: 'POST', body: { username } }),
  resetPassword: (username, code, new_password) =>
    request('/auth/reset', { method: 'POST', body: { username, code, new_password } }),
  users: () => request('/users'),
  addUser: (u) => request('/users', { method: 'POST', body: u }),
  updateUser: (id, u) => request(`/users/${id}`, { method: 'PUT', body: u }),
  dashboard: () => request('/dashboard'),
  overview: (from, to) => request(`/overview?from=${from}&to=${to}`),
  products: () => request('/products'),
  addProduct: (p) => request('/products', { method: 'POST', body: p }),
  updateUnit: (id, unit) => request(`/products/${id}/unit`, { method: 'PUT', body: { unit } }),
  updatePrice: (id, selling_price) =>
    request(`/products/${id}/price`, { method: 'PUT', body: { selling_price } }),
  updateQuantity: (id, quantity) =>
    request(`/products/${id}/quantity`, { method: 'PUT', body: { quantity } }),
  removeProduct: (id) => request(`/products/${id}`, { method: 'DELETE' }),
  removedProducts: () => request('/products/removed'),
  restoreProduct: (id) => request(`/products/${id}/restore`, { method: 'POST' }),
  importProducts: (file, commit) => upload(`/products/import${commit ? '?commit=1' : ''}`, file),
  restock: (id, quantity, unit_cost) =>
    request(`/products/${id}/restock`, { method: 'POST', body: { quantity, unit_cost } }),
  restocks: () => request('/restocks'),
  editRestock: (id, product_id, quantity) =>
    request(`/restocks/${id}`, { method: 'PUT', body: { product_id, quantity } }),
  deleteRestock: (id) => request(`/restocks/${id}`, { method: 'DELETE' }),
  reviews: (productId) => request(`/products/${productId}/reviews`),
  saveReview: (productId, rating, comment) =>
    request(`/products/${productId}/reviews`, { method: 'POST', body: { rating, comment } }),
  deleteReview: (id) => request(`/reviews/${id}`, { method: 'DELETE' }),
  sales: () => request('/sales'),
  checkout: (sale) => request('/transactions', { method: 'POST', body: sale }),
  transactions: (filters = {}) => {
    const qs = new URLSearchParams(Object.entries(filters).filter(([, v]) => v)).toString()
    return request(`/transactions${qs ? `?${qs}` : ''}`)
  },
  transaction: (id) => request(`/transactions/${id}`),
  removeSale: (id, reason) => request(`/transactions/${id}`, { method: 'DELETE', body: { reason } }),
  removedSales: () => request('/transactions/removed'),
  customers: () => request('/customers'),
  customer: (id) => request(`/customers/${id}`),
  addCustomer: (c) => request('/customers', { method: 'POST', body: c }),
  awardBonus: (id, points, reason) => request(`/customers/${id}/bonus`, { method: 'POST', body: { points, reason } }),
  loyaltyRules: () => request('/loyalty/rules'),
  debts: () => request('/debts'),
  debt: (id) => request(`/debts/${id}`),
  addDebt: (d) => request('/debts', { method: 'POST', body: d }),
  editDebt: (id, d) => request(`/debts/${id}`, { method: 'PUT', body: d }),
  debtEntry: (id, type, amount, note) => request(`/debts/${id}/entries`, { method: 'POST', body: { type, amount, note } }),
  deleteDebt: (id) => request(`/debts/${id}`, { method: 'DELETE' }),
  moneySent: (userId) => request(`/handover${userId ? `?user_id=${userId}` : ''}`),
  recordMoneySent: (m) => request('/handover', { method: 'POST', body: m }),
  deleteMoneySent: (id) => request(`/handover/${id}`, { method: 'DELETE' }),
  performance: (days) => request(`/performance${days ? `?days=${days}` : ''}`),
  settings: () => request('/settings'),
  saveSettings: (s) => request('/settings', { method: 'PUT', body: s }),
  purchaseOrders: (status) => request(`/purchase-orders${status ? `?status=${status}` : ''}`),
  createPO: (product_id, quantity, reason) => request('/purchase-orders', { method: 'POST', body: { product_id, quantity, reason } }),
  poAction: (id, action, body) => request(`/purchase-orders/${id}/${action}`, { method: 'POST', body: body || {} }),
  newProducts: () => request('/automation/new-products'),
  runAutomation: () => request('/automation/run', { method: 'POST' }),
  automationStatus: () => request('/automation/status'),
  alerts: () => request('/alerts'),
  alert: (id) => request(`/alerts/${id}`),
  testEmail: () => request('/alerts/test', { method: 'POST' }),
  smsStatus: () => request('/sms/status'),
  smsLog: () => request('/sms/log'),
  testSms: () => request('/sms/test', { method: 'POST' }),
  smsSummaryNow: () => request('/sms/summary', { method: 'POST' }),
  reportTypes: () => request('/reports/types'),
  monthlyReports: () => request('/reports/monthly'),
  viewReport: (query) => request(`/reports/view?${query}`),
  sendMonthly: (month) => request('/reports/monthly/send', { method: 'POST', body: { month } }),
  ask: (question, history) => request('/assistant', { method: 'POST', body: { question, history } }),
}

// "2026-10-31 15:24:09" -> "31 Oct, 15:24" ("Today, 15:24" for today)
export const when = (ts) => {
  if (!ts) return 'Never'
  const d = new Date(ts.replace(' ', 'T'))
  const time = d.toLocaleTimeString('en-KE', { hour: '2-digit', minute: '2-digit', hour12: false })
  if (d.toDateString() === new Date().toDateString()) return `Today, ${time}`
  return `${d.toLocaleDateString('en-KE', { day: 'numeric', month: 'short' })}, ${time}`
}

// Local date as YYYY-MM-DD, optionally offset by N days
export const isoDate = (offsetDays = 0) => {
  const d = new Date()
  d.setDate(d.getDate() + offsetDays)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

export const ksh = (n) =>
  `KSh ${Number(n || 0).toLocaleString('en-KE', { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`

// Products sold by length (wire, gas pipe): unit 'metre'. Everything else is counted in pieces.
// New products named like these start as "sold per metre" (same rule as backend/units.py default_unit)
export const defaultUnit = (name) =>
  /\bwires?\b|\bgas\s+(pipe|hose)s?\b|\bper\s+met(re|er)\b/i.test(name)
  && !/\b(cutters?|strippers?|brush(es)?|mesh|clips?|clamps?|connectors?|regulators?)\b/i.test(name) ? 'metre' : 'piece'
export const perMetre = (p) => p?.unit === 'metre'
// "12 m" for metre products, plain "12" otherwise
export const qty = (n, p) => (perMetre(p) ? `${n} m` : `${n}`)
// " / m" after a price for metre products
export const per = (p) => (perMetre(p) ? ' / m' : '')
// "12 m" for metre products, "12 units" otherwise
export const units = (n, p) => (perMetre(p) ? `${n} m` : `${n} units`)
// Sale line as text: "5 m GAS PIPE PER METER" or "2× PHONE CHARGER"
export const itemText = (i) => `${perMetre(i) ? `${i.quantity} m` : `${i.quantity}×`} ${i.product_name}`
