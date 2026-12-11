import { useCallback, useEffect, useState } from 'react'

type Invoice = {
  id: number; client_name: string; agent_name: string; version: number
  status: string; payment_status: string; overdue: boolean
  lines: { item_code: string; quantity: string; unit_price_yen: number; tax_rate: number }[]
  total_yen: number; verdict: string; reasons: { message: string }[]
  caught_yen: number; due_date: string; paid_yen: number
  period_start: string; period_end: string
}
type Reminder = { id: number; invoice_id: number; body: string; status: string; scheduled_for: string }
type Inbox = { invoices: Invoice[]; reminders: Reminder[]; fail_count: number
  caught_yen: number; streak: number; approval_limit_yen: number }
type Ledger = { invoices: Invoice[]; monthly: { month: string; issued_yen: number; paid_yen: number }[]
  caught_yen: number }
type Client = { id: number; name: string; terms_versions: unknown[]; confirmed_terms_version: number | null }
type Agent = { id: number; name: string; key_id: string; is_demo: boolean; revoked: boolean }

const yen = (n: number) => `${n.toLocaleString()}円`
const statusLabel: Record<string, string> = {
  pending: '承認待ち', hold: '保留中', returned: '差し戻し済み',
  issued: '発行済み', voided: '取消済み',
}
const paymentLabel: Record<string, string> = {
  unpaid: '未入金', partial: '一部入金', paid: '入金済み', diff_review: '差額要確認',
}

/**
 * 金額入力を円の整数として読む。全角数字と桁区切りのカンマは受け付ける。
 * 空・非数値・負数・小数・安全に表せない巨大な数は null（入力エラー）。
 * 上限などの業務判定はサーバーが行う。
 */
function parseYenInput(raw: string): number | null {
  const normalized = raw.trim()
    .replace(/[０-９]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0))
    .replace(/[,，]/g, '')
  if (!/^\d+$/.test(normalized)) return null
  const value = Number(normalized)
  return Number.isSafeInteger(value) ? value : null
}

function csrfToken(): string {
  const m = document.cookie.match(/(?:^|; )banto_csrf=([^;]*)/)
  return m ? decodeURIComponent(m[1]) : ''
}

async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = init.method || 'GET'
  const res = await fetch(path, {
    ...init,
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json',
      ...(method !== 'GET' ? { 'X-CSRF-Token': csrfToken() } : {}),
      ...(init.headers || {}) },
  })
  if (!res.ok) {
    const data = await res.json().catch(() => ({}))
    throw new Error(data.detail || `エラー (${res.status})`)
  }
  return res.json()
}

export default function App() {
  const [loggedIn, setLoggedIn] = useState(false)
  const [authChecked, setAuthChecked] = useState(false)
  const [tab, setTab] = useState<'inbox' | 'ledger' | 'settings'>('inbox')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [inbox, setInbox] = useState<Inbox | null>(null)
  const [ledger, setLedger] = useState<Ledger | null>(null)
  const [clients, setClients] = useState<Client[]>([])
  const [agents, setAgents] = useState<Agent[]>([])
  const [stamp, setStamp] = useState('')
  const [demoNote, setDemoNote] = useState('')

  const reload = useCallback(async () => {
    if (!loggedIn) return
    try {
      const [i, l, c, a] = await Promise.all([
        api<Inbox>('/api/inbox'), api<Ledger>('/api/ledger'),
        api<Client[]>('/api/clients'), api<Agent[]>('/api/agents'),
      ])
      setInbox(i); setLedger(l); setClients(c); setAgents(a)
    } catch (e) { setError(String((e as Error).message)) }
  }, [loggedIn])

  useEffect(() => { reload() }, [reload])

  // httpOnlyクッキーのセッションが残っていればログイン済みとして開く
  useEffect(() => {
    api('/api/me').then(() => setLoggedIn(true)).catch(() => {})
      .finally(() => setAuthChecked(true))
  }, [])

  async function login(e: React.FormEvent) {
    e.preventDefault()
    // 空白のみは未入力として扱う（メールは前後の空白を取り除いて送る）
    if (!email.trim() || !password.trim()) {
      setError('メールアドレスとパスワードを入力してください。')
      return
    }
    try {
      await api('/api/login', {
        method: 'POST', body: JSON.stringify({ email: email.trim(), password }),
      })
      setLoggedIn(true); setError('')
    } catch (e) { setError(String((e as Error).message)) }
  }

  async function act(path: string, body: unknown = {}, stampText = '') {
    try {
      await api(path, { method: 'POST', body: JSON.stringify(body) })
      if (stampText) { setStamp(stampText); setTimeout(() => setStamp(''), 1400) }
      setError(''); await reload()
    } catch (e) { setError(String((e as Error).message)) }
  }

  async function runDemo() {
    try {
      const r = await api<{ note: string }>('/api/demo/run', { method: 'POST' })
      setDemoNote(r.note); await reload()
    } catch (e) { setError(String((e as Error).message)) }
  }

  async function logout() {
    try { await api('/api/logout', { method: 'POST' }) } catch { /* 画面は戻す */ }
    setLoggedIn(false); setInbox(null); setLedger(null)
  }

  if (!authChecked) {
    return <main className="login"><h1>番頭SaaS</h1><p>読み込んでいます。</p></main>
  }

  if (!loggedIn) {
    return (
      <main className="login">
        <h1>番頭SaaS</h1>
        <p>AIは提案まで、プログラムは判定まで、人は決定まで。</p>
        <form className="login-form" onSubmit={login} noValidate>
          <label>メールアドレス
            <input type="email" autoComplete="username" placeholder="メールアドレス"
              value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label>パスワード
            <input type="password" autoComplete="current-password" placeholder="パスワード"
              value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
          <button type="submit">ログイン</button>
        </form>
        {error && <p className="error" role="alert">{error}</p>}
      </main>
    )
  }

  const maxMonthly = Math.max(1, ...(ledger?.monthly.map((m) => Math.max(m.issued_yen, m.paid_yen)) || [1]))

  return (
    <main>
      <header>
        <h1>番頭SaaS</h1>
        <nav aria-label="画面の切り替え">
          <button className={tab === 'inbox' ? 'active' : ''} aria-current={tab === 'inbox' ? 'page' : undefined}
            onClick={() => setTab('inbox')}>承認箱</button>
          <button className={tab === 'ledger' ? 'active' : ''} aria-current={tab === 'ledger' ? 'page' : undefined}
            onClick={() => setTab('ledger')}>帳簿</button>
          <button className={tab === 'settings' ? 'active' : ''} aria-current={tab === 'settings' ? 'page' : undefined}
            onClick={() => setTab('settings')}>設定</button>
          <button onClick={logout}>ログアウト</button>
        </nav>
      </header>
      {error && <p className="error" role="alert">{error}</p>}
      {stamp && <div className="stamp" role="status">{stamp}</div>}

      {tab === 'inbox' && inbox && (
        <section>
          <h2>承認箱</h2>
          <div className="stats">
            <div>承認待ち<b>{inbox.invoices.length}件</b></div>
            <div>差し戻し済みFAIL<b>{inbox.fail_count}件</b></div>
            <div>捕まえた金額<b>{yen(inbox.caught_yen)}</b></div>
            <div>連続確認<b>{inbox.streak}回</b></div>
          </div>
          <button onClick={runDemo}>デモを実行する</button>
          <p className="note">{demoNote || 'デモはAIではありません。決められた手順で提出する台本です。'}</p>
          {inbox.invoices.map((inv) => (
            <InvoiceCard key={inv.id} inv={inv} limit={inbox.approval_limit_yen} act={act} setError={setError} />
          ))}
          {inbox.invoices.length === 0 && <p>承認待ちはありません。</p>}
          {inbox.reminders.map((r) => (
            <article key={r.id} className="card warn">
              <h3>催促案（{r.scheduled_for}）</h3>
              <p>{r.body}</p>
              {r.status === 'pending' && <>
                <button onClick={() => act(`/api/reminders/${r.id}/approve`, {}, '承認')}>判子を押す</button>
                <button onClick={() => act(`/api/reminders/${r.id}/return`, { reason: '文面を見直す' })}>差し戻す</button>
              </>}
              {r.status === 'approved' && (
                <button onClick={() => act(`/api/reminders/${r.id}/sent`)}>外部で送信したので記録する</button>
              )}
            </article>
          ))}
        </section>
      )}

      {tab === 'ledger' && ledger && (
        <section>
          <h2>月の積み上がり</h2>
          <p className="note">青が発行、緑が入金です。</p>
          {ledger.monthly.map((m) => (
            <div key={m.month} className="bar-row">
              <span>{m.month}</span>
              <div className="bars" aria-hidden="true">
                <div className="bar issued" style={{ width: `${(m.issued_yen / maxMonthly) * 100}%` }} />
                <div className="bar paid" style={{ width: `${(m.paid_yen / maxMonthly) * 100}%` }} />
              </div>
              <span>発行{yen(m.issued_yen)}／入金{yen(m.paid_yen)}</span>
            </div>
          ))}
          <p>捕まえた金額の合計: {yen(ledger.caught_yen)}</p>
          {ledger.invoices.map((inv) => (
            <article key={inv.id} className="card">
              <h3>{inv.client_name} {yen(inv.total_yen)}</h3>
              <p>状態: {statusLabel[inv.status] ?? inv.status}／入金: {paymentLabel[inv.payment_status] ?? inv.payment_status}
                {inv.overdue && <b className="overdue"> 期限超過</b>}
                ／期日: {inv.due_date}／入金済み: {yen(inv.paid_yen)}</p>
              {inv.status === 'issued' && inv.payment_status !== 'paid' && (
                <PaymentForm inv={inv} act={act} setError={setError} />
              )}
              {inv.status === 'issued' && inv.paid_yen === 0 && (
                <button onClick={() => act(`/api/invoices/${inv.id}/void`, { reason: '誤発行のため' })}>
                  取消する</button>
              )}
            </article>
          ))}
        </section>
      )}

      {tab === 'settings' && (
        <Settings clients={clients} agents={agents} reload={reload}
          limit={inbox?.approval_limit_yen ?? 100000} setError={setError} />
      )}
      <footer>源泉徴収と適格請求書は対象外です。実メールの送信は行いません。</footer>
    </main>
  )
}

function InvoiceCard({ inv, limit, act, setError }: {
  inv: Invoice; limit: number
  act: (path: string, body?: unknown, stamp?: string) => Promise<void>
  setError: (s: string) => void
}) {
  const [amount, setAmount] = useState('')
  const [reason, setReason] = useState('')
  const overLimit = inv.total_yen > limit

  function approve() {
    let amountInput: number | null = null
    if (overLimit) {
      amountInput = parseYenInput(amount)
      if (amountInput === null) {
        setError('承認金額は0以上の整数（円）で入力してください。')
        return
      }
    }
    // 要確認の承認は理由が必須。空白のみは未入力として扱う
    if (inv.verdict === '要確認' && !reason.trim()) {
      setError('要確認を承認する理由を入力してください。')
      return
    }
    act(`/api/invoices/${inv.id}/approve`,
      { amount_input: amountInput, reason: reason.trim() || null }, '承認')
  }

  return (
    <article className={`card ${inv.verdict === 'PASS' ? 'pass' : 'warn'}`}>
      <h3>{inv.client_name} {yen(inv.total_yen)} <span className="verdict">{inv.verdict}</span></h3>
      <p>{inv.agent_name}／第{inv.version}版／対象期間 {inv.period_start}〜{inv.period_end}
        ／期日 {inv.due_date}{inv.status === 'hold' && '／保留中'}</p>
      <ul>
        {inv.lines.map((l, i) => (
          <li key={i}>{l.item_code} 数量{l.quantity} × {yen(l.unit_price_yen)}（税率{l.tax_rate}%）</li>
        ))}
      </ul>
      {inv.reasons.map((r, i) => <p key={i} className="reason">{r.message}</p>)}
      {overLimit && (
        <label>承認金額（{inv.client_name}）
          <input inputMode="numeric" placeholder={`承認上限を超えています。金額 ${inv.total_yen} を入力`}
            value={amount} onChange={(e) => setAmount(e.target.value)} />
        </label>
      )}
      {inv.verdict === '要確認' && (
        <label>要確認を承認する理由（{inv.client_name}）
          <input placeholder="要確認を承認する理由" value={reason}
            onChange={(e) => setReason(e.target.value)} />
        </label>
      )}
      {inv.status === 'hold' ? (
        <button onClick={() => act(`/api/invoices/${inv.id}/release-hold`,
          { reason: reason.trim() || '確認した' })}>
          保留を解除する</button>
      ) : (
        <button onClick={approve}>判子を押す</button>
      )}
      <button onClick={() => act(`/api/invoices/${inv.id}/return`,
        { reason: reason.trim() || '見直しが必要' })}>
        差し戻す</button>
    </article>
  )
}

function PaymentForm({ inv, act, setError }: {
  inv: Invoice; act: (path: string, body?: unknown, stamp?: string) => Promise<void>
  setError: (s: string) => void
}) {
  const [amount, setAmount] = useState('')
  const [diffReason, setDiffReason] = useState('')

  function record() {
    const amountYen = parseYenInput(amount)
    if (amountYen === null || amountYen === 0) {
      setError('入金額は1円以上の整数で入力してください。')
      return
    }
    act(`/api/invoices/${inv.id}/payment`, {
      amount_yen: amountYen, paid_date: new Date().toISOString().slice(0, 10),
      diff_reason: diffReason.trim() || null,
    }, '入金')
  }

  return (
    <div>
      <label>入金額（{inv.client_name}）
        <input inputMode="numeric" placeholder="入金額" value={amount}
          onChange={(e) => setAmount(e.target.value)} />
      </label>
      <label>差額の理由（{inv.client_name}、ある場合）
        <input placeholder="差額の理由（ある場合）" value={diffReason}
          onChange={(e) => setDiffReason(e.target.value)} />
      </label>
      <button onClick={record}>入金を記録する</button>
    </div>
  )
}

function Settings({ clients, agents, reload, limit, setError }: {
  clients: Client[]; agents: Agent[]; limit: number
  reload: () => Promise<void>; setError: (s: string) => void
}) {
  const [clientName, setClientName] = useState('')
  const [agentName, setAgentName] = useState('')
  const [newKey, setNewKey] = useState('')
  const [limitInput, setLimitInput] = useState(String(limit))
  const terms = { items: [{ item_code: 'WORK', unit_price_yen: 5000, quantity_limit: '100',
    tax_rate: 10, valid_from: null, valid_to: null }], allow_discount: false,
    discount_max_rate_percent: null, discount_max_yen: null }

  async function run(fn: () => Promise<void>) {
    try { await fn(); setError(''); await reload() }
    catch (e) { setError(String((e as Error).message)) }
  }

  return (
    <section>
      <h2>取引先と契約条件</h2>
      {clients.map((c) => (
        <article key={c.id} className="card">
          <h3>{c.name}</h3>
          <p>契約条件 {c.terms_versions.length}版／確定版: {c.confirmed_terms_version ?? '未確定'}</p>
          {c.terms_versions.map((_, i) => c.confirmed_terms_version === i + 1 ? (
            <span key={i} className="note">第{i + 1}版は確定済みです。</span>
          ) : (
            <button key={i} onClick={() => run(async () => {
              await api(`/api/clients/${c.id}/confirm-terms`,
                { method: 'POST', body: JSON.stringify({ version: i + 1 }) })
            })}>第{i + 1}版を確定する</button>
          ))}
        </article>
      ))}
      <label>取引先名
        <input placeholder="取引先名" value={clientName} onChange={(e) => setClientName(e.target.value)} />
      </label>
      <button onClick={() => run(async () => {
        if (!clientName.trim()) throw new Error('取引先名を入力してください。')
        await api('/api/clients', { method: 'POST',
          body: JSON.stringify({ name: clientName.trim(), terms }) })
      })}>取引先と契約条件の候補を登録する</button>
      <p className="note">候補の内容は、品目WORK・単価5,000円・数量上限100・税率10%です。
        確定するまで判定には使いません。</p>

      <h2>エージェント</h2>
      {agents.map((a) => (
        <article key={a.id} className="card">
          <h3>{a.name}{a.is_demo && '（デモ）'}</h3>
          <p>キー識別子: {a.key_id}／{a.revoked ? '失効済み' : '有効'}</p>
          {!a.revoked && (
            <button onClick={() => run(async () => {
              await api(`/api/agents/${a.id}/revoke`, { method: 'POST' })
            })}>失効させる</button>
          )}
        </article>
      ))}
      <label>エージェント名
        <input placeholder="エージェント名" value={agentName} onChange={(e) => setAgentName(e.target.value)} />
      </label>
      <button onClick={() => run(async () => {
        if (!agentName.trim()) throw new Error('エージェント名を入力してください。')
        const r = await api<{ api_key: string }>('/api/agents',
          { method: 'POST', body: JSON.stringify({ name: agentName.trim() }) })
        setNewKey(r.api_key)
      })}>エージェントを登録する</button>
      {newKey && <p className="note">APIキー（この一度だけ表示）: {newKey}</p>}

      <h2>承認の上限</h2>
      <label>承認上限（円）
        <input inputMode="numeric" value={limitInput} onChange={(e) => setLimitInput(e.target.value)} />
      </label>
      <button onClick={() => run(async () => {
        const value = parseYenInput(limitInput)
        if (value === null) throw new Error('承認上限は0以上の整数（円）で入力してください。')
        await api('/api/settings/approval-limit', { method: 'POST',
          body: JSON.stringify({ approval_limit_yen: value }) })
      })}>上限を変更する</button>
    </section>
  )
}
