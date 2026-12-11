import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import App from './App'

// ---- モックfetch ----------------------------------------------------------

type Call = { path: string; method: string; body: Record<string, unknown> | null; headers: Record<string, string> }

type State = {
  inbox: Record<string, unknown>
  ledger: Record<string, unknown>
  clients: unknown[]
  agents: unknown[]
  loginOk: boolean
  authenticated: boolean
  // POSTを受けたときに状態を変えたり、応答本文を返したりする
  onPost?: (path: string, body: Record<string, unknown> | null) => unknown
}

const emptyInbox = (over: Record<string, unknown> = {}) => ({
  invoices: [], reminders: [], fail_count: 0, caught_yen: 0, streak: 0,
  approval_limit_yen: 100000, ...over,
})
const emptyLedger = (over: Record<string, unknown> = {}) => ({
  invoices: [], monthly: [], caught_yen: 0, ...over,
})

function makeState(over: Partial<State> = {}): State {
  return {
    inbox: emptyInbox(), ledger: emptyLedger(), clients: [], agents: [],
    loginOk: true, authenticated: false, ...over,
  }
}

function invoice(over: Record<string, unknown> = {}) {
  return {
    id: 1, client_name: '取引先A', agent_name: '実エージェント用', version: 2,
    status: 'pending', payment_status: 'unpaid', overdue: false,
    lines: [{ item_code: 'WORK', quantity: '10', unit_price_yen: 5000, tax_rate: 10 }],
    total_yen: 55000, verdict: 'PASS', reasons: [], caught_yen: 0,
    due_date: '2027-01-31', paid_yen: 0,
    period_start: '2026-12-01', period_end: '2026-12-31', ...over,
  }
}

function installFetch(state: State): Call[] {
  const calls: Call[] = []
  const respond = (status: number, data: unknown) => ({
    ok: status < 400, status, json: async () => data,
  })
  const fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const path = String(input)
    const method = init.method || 'GET'
    const body = init.body ? JSON.parse(String(init.body)) : null
    calls.push({ path, method, body, headers: (init.headers || {}) as Record<string, string> })
    if (path === '/api/login') {
      if (state.loginOk) {
        document.cookie = 'banto_csrf=test-csrf'
        return respond(200, { email: 'demo@example.com', approval_limit_yen: 100000 })
      }
      return respond(401, { detail: 'メールアドレスまたはパスワードが違います' })
    }
    if (path === '/api/me') {
      return state.authenticated
        ? respond(200, { email: 'demo@example.com', approval_limit_yen: 100000 })
        : respond(401, { detail: 'ログインが必要です' })
    }
    if (path === '/api/logout') {
      document.cookie = 'banto_csrf=; Max-Age=0'
      return respond(200, { logged_out: true })
    }
    if (method === 'GET') {
      if (path === '/api/inbox') return respond(200, state.inbox)
      if (path === '/api/ledger') return respond(200, state.ledger)
      if (path === '/api/clients') return respond(200, state.clients)
      if (path === '/api/agents') return respond(200, state.agents)
    }
    const custom = state.onPost?.(path, body)
    if (custom !== undefined) return respond(200, custom)
    if (path === '/api/demo/run') {
      return respond(200, { note: 'デモはAIではありません。決められた手順で提出する台本です。' })
    }
    if (path === '/api/agents') return respond(201, { id: 9, name: body?.name, api_key: 'test-key-shown-once' })
    return respond(200, {})
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

const postsTo = (calls: Call[], path: string) =>
  calls.filter((c) => c.method === 'POST' && c.path === path)

async function renderLoggedIn(state: State) {
  state.authenticated = true
  document.cookie = 'banto_csrf=test-csrf'
  const calls = installFetch(state)
  const view = render(<App />)
  await screen.findByRole('button', { name: 'デモを実行する' })
  return { calls, ...view }
}

afterEach(() => {
  cleanup()
  document.cookie = 'banto_csrf=; Max-Age=0'
  localStorage.clear()
  vi.unstubAllGlobals()
})

// ---- ログイン --------------------------------------------------------------

describe('ログイン', () => {
  it('タイトル・入力欄・ボタンを表示する', async () => {
    installFetch(makeState())
    render(<App />)
    await screen.findByRole('button', { name: 'ログイン' })
    expect(screen.getByRole('heading', { name: '番頭SaaS' })).toBeTruthy()
    expect(screen.getByText('AIは提案まで、プログラムは判定まで、人は決定まで。')).toBeTruthy()
    expect(screen.getByPlaceholderText('メールアドレス')).toBeTruthy()
    expect(screen.getByPlaceholderText('パスワード')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'ログイン' })).toBeTruthy()
  })

  it('成功するとクッキーセッションで承認箱を表示し、トークンを保存しない', async () => {
    const calls = installFetch(makeState())
    render(<App />)
    await screen.findByRole('button', { name: 'ログイン' })
    fireEvent.change(screen.getByPlaceholderText('メールアドレス'), { target: { value: 'demo@example.com' } })
    fireEvent.change(screen.getByPlaceholderText('パスワード'), { target: { value: 'secret-pass' } })
    fireEvent.click(screen.getByRole('button', { name: 'ログイン' }))
    await screen.findByRole('button', { name: 'デモを実行する' })
    expect(localStorage.getItem('banto_token')).toBeNull()
    expect(postsTo(calls, '/api/login')[0].body).toEqual(
      { email: 'demo@example.com', password: 'secret-pass' })
    // 変更系リクエストにはCSRFヘッダーが付く
    fireEvent.click(screen.getByRole('button', { name: 'デモを実行する' }))
    await waitFor(() => expect(postsTo(calls, '/api/demo/run')).toHaveLength(1))
    expect(postsTo(calls, '/api/demo/run')[0].headers['X-CSRF-Token']).toBe('test-csrf')
    expect(screen.getByText('承認待ちはありません。')).toBeTruthy()
  })

  it('失敗するとエラーを表示し、ログイン画面のままになる', async () => {
    installFetch(makeState({ loginOk: false }))
    render(<App />)
    await screen.findByRole('button', { name: 'ログイン' })
    fireEvent.change(screen.getByPlaceholderText('メールアドレス'), { target: { value: 'demo@example.com' } })
    fireEvent.change(screen.getByPlaceholderText('パスワード'), { target: { value: 'wrong' } })
    fireEvent.click(screen.getByRole('button', { name: 'ログイン' }))
    await screen.findByText('メールアドレスまたはパスワードが違います')
    expect(screen.getByRole('button', { name: 'ログイン' })).toBeTruthy()
    expect(localStorage.getItem('banto_token')).toBeNull()
  })
})

// ---- 承認箱 ----------------------------------------------------------------

describe('承認箱', () => {
  it('空状態と統計、「AIではありません」表示を出す', async () => {
    await renderLoggedIn(makeState({
      inbox: emptyInbox({ fail_count: 1, caught_yen: 5000, streak: 3 }),
    }))
    expect(screen.getByText('承認待ちはありません。')).toBeTruthy()
    expect(screen.getByText('差し戻し済みFAIL')).toBeTruthy()
    expect(screen.getByText('1件')).toBeTruthy()
    expect(screen.getByText('5,000円')).toBeTruthy()
    expect(screen.getByText('3回')).toBeTruthy()
    expect(screen.getByText(/デモはAIではありません/)).toBeTruthy()
  })

  it('PASSカードを表示し、判子で承認APIを呼んでカードが消える', async () => {
    const state = makeState({ inbox: emptyInbox({ invoices: [invoice()] }) })
    state.onPost = (path) => {
      if (path === '/api/invoices/1/approve') state.inbox = emptyInbox()
    }
    const { calls } = await renderLoggedIn(state)
    const card = screen.getByText(/取引先A/).closest('article')!
    expect(within(card).getByText(/55,000円/)).toBeTruthy()
    expect(within(card).getByText('PASS')).toBeTruthy()
    expect(within(card).getByText(/WORK 数量10 × 5,000円（税率10%）/)).toBeTruthy()
    expect(within(card).getByText(/実エージェント用／第2版/)).toBeTruthy()
    // 上限以下・PASSなので金額入力も理由入力も出ない
    expect(within(card).queryByPlaceholderText(/承認上限を超えています/)).toBeNull()
    expect(within(card).queryByPlaceholderText('要確認を承認する理由')).toBeNull()

    fireEvent.click(within(card).getByRole('button', { name: '判子を押す' }))
    await screen.findByText('承認待ちはありません。')
    expect(postsTo(calls, '/api/invoices/1/approve')[0].body).toEqual(
      { amount_input: null, reason: null })
    expect(screen.getByText('承認')).toBeTruthy() // 判子の表示
  })

  it('差し戻しボタンで理由付きで差し戻しAPIを呼ぶ', async () => {
    const state = makeState({ inbox: emptyInbox({ invoices: [invoice()] }) })
    const { calls } = await renderLoggedIn(state)
    fireEvent.click(screen.getByRole('button', { name: '差し戻す' }))
    await waitFor(() => expect(postsTo(calls, '/api/invoices/1/return')).toHaveLength(1))
    expect(postsTo(calls, '/api/invoices/1/return')[0].body).toEqual({ reason: '見直しが必要' })
  })

  it('要確認カードは理由を入力して承認に渡す', async () => {
    const inv = invoice({
      verdict: '要確認',
      reasons: [{ message: '契約条件にない品目です' }],
    })
    const { calls } = await renderLoggedIn(makeState({ inbox: emptyInbox({ invoices: [inv] }) }))
    expect(screen.getByText('要確認')).toBeTruthy()
    expect(screen.getByText('契約条件にない品目です')).toBeTruthy()
    fireEvent.change(screen.getByPlaceholderText('要確認を承認する理由'),
      { target: { value: '口頭で合意済み' } })
    fireEvent.click(screen.getByRole('button', { name: '判子を押す' }))
    await waitFor(() => expect(postsTo(calls, '/api/invoices/1/approve')).toHaveLength(1))
    expect(postsTo(calls, '/api/invoices/1/approve')[0].body).toEqual(
      { amount_input: null, reason: '口頭で合意済み' })
  })

  it('承認上限を超えると金額入力欄が出て、入力額を承認に渡す', async () => {
    const inv = invoice({ total_yen: 150000 })
    const { calls } = await renderLoggedIn(makeState({ inbox: emptyInbox({ invoices: [inv] }) }))
    const input = screen.getByPlaceholderText(/承認上限を超えています。金額 150000 を入力/)
    fireEvent.change(input, { target: { value: '150000' } })
    fireEvent.click(screen.getByRole('button', { name: '判子を押す' }))
    await waitFor(() => expect(postsTo(calls, '/api/invoices/1/approve')).toHaveLength(1))
    expect(postsTo(calls, '/api/invoices/1/approve')[0].body).toEqual(
      { amount_input: 150000, reason: null })
  })

  it('保留カードは判子の代わりに保留解除ボタンを出す', async () => {
    const inv = invoice({ status: 'hold' })
    const { calls } = await renderLoggedIn(makeState({ inbox: emptyInbox({ invoices: [inv] }) }))
    expect(screen.getByText(/保留中/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: '判子を押す' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '保留を解除する' }))
    await waitFor(() => expect(postsTo(calls, '/api/invoices/1/release-hold')).toHaveLength(1))
    expect(postsTo(calls, '/api/invoices/1/release-hold')[0].body).toEqual({ reason: '確認した' })
  })

  it('催促案（承認待ち）は判子と差し戻しができる', async () => {
    const reminder = {
      id: 5, invoice_id: 1, body: '入金のご確認をお願いいたします。',
      status: 'pending', scheduled_for: '2027-01-28',
    }
    const { calls } = await renderLoggedIn(makeState({
      inbox: emptyInbox({ reminders: [reminder] }),
    }))
    expect(screen.getByText(/催促案（2027-01-28）/)).toBeTruthy()
    expect(screen.getByText('入金のご確認をお願いいたします。')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '判子を押す' }))
    await waitFor(() => expect(postsTo(calls, '/api/reminders/5/approve')).toHaveLength(1))
  })

  it('催促案（承認済み）は送信済み記録ボタンだけを出す', async () => {
    const reminder = {
      id: 5, invoice_id: 1, body: '催促文', status: 'approved', scheduled_for: '2027-01-28',
    }
    const { calls } = await renderLoggedIn(makeState({
      inbox: emptyInbox({ reminders: [reminder] }),
    }))
    expect(screen.queryByRole('button', { name: '判子を押す' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '外部で送信したので記録する' }))
    await waitFor(() => expect(postsTo(calls, '/api/reminders/5/sent')).toHaveLength(1))
  })

  it('デモ実行でFAIL件数・捕まえた金額・PASSカードが反映される', async () => {
    const state = makeState()
    state.onPost = (path) => {
      if (path === '/api/demo/run') {
        state.inbox = emptyInbox({
          invoices: [invoice({ client_name: 'デモ取引先' })],
          fail_count: 1, caught_yen: 5000,
        })
      }
    }
    const { calls, container } = await renderLoggedIn(state)
    fireEvent.click(screen.getByRole('button', { name: 'デモを実行する' }))
    await screen.findByText(/デモ取引先/)
    expect(postsTo(calls, '/api/demo/run')).toHaveLength(1)
    const stats = within(container.querySelector('.stats') as HTMLElement)
    expect(stats.getAllByText('1件')).toHaveLength(2) // 承認待ちとFAIL
    expect(stats.getByText('5,000円')).toBeTruthy()
    expect(screen.getByText('PASS')).toBeTruthy()
    expect(screen.getByText(/デモはAIではありません/)).toBeTruthy()
  })
})

// ---- 帳簿 ------------------------------------------------------------------

describe('帳簿', () => {
  async function openLedger(state: State) {
    const result = await renderLoggedIn(state)
    fireEvent.click(screen.getByRole('button', { name: '帳簿' }))
    await screen.findByText('月の積み上がり')
    return result
  }

  it('月次バーと凡例、発行・入金の金額を表示する', async () => {
    const { container } = await openLedger(makeState({
      ledger: emptyLedger({
        monthly: [{ month: '2026-12', issued_yen: 110000, paid_yen: 55000 }],
        caught_yen: 5000,
      }),
    }))
    expect(screen.getByText('青が発行、緑が入金です。')).toBeTruthy()
    expect(screen.getByText('2026-12')).toBeTruthy()
    expect(screen.getByText('発行110,000円／入金55,000円')).toBeTruthy()
    expect(screen.getByText('捕まえた金額の合計: 5,000円')).toBeTruthy()
    const issued = container.querySelector('.bar.issued') as HTMLElement
    const paid = container.querySelector('.bar.paid') as HTMLElement
    expect(issued.style.width).toBe('100%')
    expect(paid.style.width).toBe('50%')
  })

  it('状態ラベルを日本語で表示し、期限超過を示す', async () => {
    await openLedger(makeState({
      ledger: emptyLedger({
        invoices: [
          invoice({ id: 1, status: 'issued', payment_status: 'unpaid', overdue: true }),
          invoice({ id: 2, status: 'issued', payment_status: 'partial', paid_yen: 10000 }),
          invoice({ id: 3, status: 'issued', payment_status: 'paid', paid_yen: 55000 }),
          invoice({ id: 4, status: 'issued', payment_status: 'diff_review', paid_yen: 50000 }),
          invoice({ id: 5, status: 'voided', payment_status: 'unpaid' }),
        ],
      }),
    }))
    expect(screen.getByText(/状態: 発行済み／入金: 未入金/)).toBeTruthy()
    expect(screen.getByText('期限超過')).toBeTruthy()
    expect(screen.getByText(/入金: 一部入金/)).toBeTruthy()
    expect(screen.getByText(/入金: 入金済み/)).toBeTruthy()
    expect(screen.getByText(/入金: 差額要確認/)).toBeTruthy()
    expect(screen.getByText(/状態: 取消済み/)).toBeTruthy()
  })

  it('入金フォームから金額と差額理由を記録する', async () => {
    const { calls } = await openLedger(makeState({
      ledger: emptyLedger({
        invoices: [invoice({ status: 'issued', payment_status: 'unpaid' })],
      }),
    }))
    fireEvent.change(screen.getByPlaceholderText('入金額'), { target: { value: '50000' } })
    fireEvent.change(screen.getByPlaceholderText('差額の理由（ある場合）'),
      { target: { value: '振込手数料を差し引いたため' } })
    fireEvent.click(screen.getByRole('button', { name: '入金を記録する' }))
    await waitFor(() => expect(postsTo(calls, '/api/invoices/1/payment')).toHaveLength(1))
    const body = postsTo(calls, '/api/invoices/1/payment')[0].body!
    expect(body.amount_yen).toBe(50000)
    expect(body.diff_reason).toBe('振込手数料を差し引いたため')
    expect(String(body.paid_date)).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })

  it('取消ボタンは未入金の発行済みだけに出て、取消APIを呼ぶ', async () => {
    const { calls } = await openLedger(makeState({
      ledger: emptyLedger({
        invoices: [
          invoice({ id: 1, status: 'issued', payment_status: 'unpaid', paid_yen: 0 }),
          invoice({ id: 2, status: 'issued', payment_status: 'partial', paid_yen: 10000 }),
          invoice({ id: 3, status: 'issued', payment_status: 'paid', paid_yen: 55000 }),
          invoice({ id: 4, status: 'voided', payment_status: 'unpaid', paid_yen: 0 }),
        ],
      }),
    }))
    // 取消は id=1 の1件だけ、入金フォームは未入金と一部入金の2件
    expect(screen.getAllByRole('button', { name: '取消する' })).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: '入金を記録する' })).toHaveLength(2)
    fireEvent.click(screen.getByRole('button', { name: '取消する' }))
    await waitFor(() => expect(postsTo(calls, '/api/invoices/1/void')).toHaveLength(1))
    expect(postsTo(calls, '/api/invoices/1/void')[0].body).toEqual({ reason: '誤発行のため' })
  })
})

// ---- 設定 ------------------------------------------------------------------

describe('設定', () => {
  async function openSettings(state: State) {
    const result = await renderLoggedIn(state)
    fireEvent.click(screen.getByRole('button', { name: '設定' }))
    await screen.findByText('取引先と契約条件')
    return result
  }

  it('取引先の確定状態を表示し、未確定版を確定できる', async () => {
    const { calls } = await openSettings(makeState({
      clients: [
        { id: 1, name: '取引先A', terms_versions: [{}, {}], confirmed_terms_version: 1 },
        { id: 2, name: '取引先B', terms_versions: [{}], confirmed_terms_version: null },
      ],
    }))
    expect(screen.getByText('契約条件 2版／確定版: 1')).toBeTruthy()
    expect(screen.getByText('第1版は確定済みです。')).toBeTruthy()
    expect(screen.getByText('契約条件 1版／確定版: 未確定')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '第2版を確定する' }))
    await waitFor(() => expect(postsTo(calls, '/api/clients/1/confirm-terms')).toHaveLength(1))
    expect(postsTo(calls, '/api/clients/1/confirm-terms')[0].body).toEqual({ version: 2 })
  })

  it('取引先と契約条件の候補を登録できる', async () => {
    const { calls } = await openSettings(makeState())
    expect(screen.getByText(/確定するまで判定には使いません/)).toBeTruthy()
    fireEvent.change(screen.getByPlaceholderText('取引先名'), { target: { value: '新しい取引先' } })
    fireEvent.click(screen.getByRole('button', { name: '取引先と契約条件の候補を登録する' }))
    await waitFor(() => expect(postsTo(calls, '/api/clients')).toHaveLength(1))
    const body = postsTo(calls, '/api/clients')[0].body!
    expect(body.name).toBe('新しい取引先')
    expect(body.terms).toEqual({
      items: [{ item_code: 'WORK', unit_price_yen: 5000, quantity_limit: '100',
        tax_rate: 10, valid_from: null, valid_to: null }],
      allow_discount: false,
      discount_max_rate_percent: null, discount_max_yen: null,
    })
  })

  it('エージェントの有効・失効を表示し、有効なものだけ失効できる', async () => {
    const { calls } = await openSettings(makeState({
      agents: [
        { id: 1, name: 'デモエージェント（台本）', key_id: 'demo-key-id', is_demo: true, revoked: false },
        { id: 2, name: '実エージェント用', key_id: 'real-key-id', is_demo: false, revoked: true },
      ],
    }))
    expect(screen.getByText(/デモエージェント（台本）（デモ）/)).toBeTruthy()
    expect(screen.getByText('キー識別子: demo-key-id／有効')).toBeTruthy()
    expect(screen.getByText('キー識別子: real-key-id／失効済み')).toBeTruthy()
    expect(screen.getAllByRole('button', { name: '失効させる' })).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: '失効させる' }))
    await waitFor(() => expect(postsTo(calls, '/api/agents/1/revoke')).toHaveLength(1))
  })

  it('登録したAPIキーは一度だけ表示され、画面を離れると消える', async () => {
    const { calls } = await openSettings(makeState())
    fireEvent.change(screen.getByPlaceholderText('エージェント名'), { target: { value: '新しいエージェント' } })
    fireEvent.click(screen.getByRole('button', { name: 'エージェントを登録する' }))
    await screen.findByText(/APIキー（この一度だけ表示）: test-key-shown-once/)
    expect(postsTo(calls, '/api/agents')[0].body).toEqual({ name: '新しいエージェント' })
    // 別のタブへ移って戻ると、キーはもう表示されない
    fireEvent.click(screen.getByRole('button', { name: '承認箱' }))
    fireEvent.click(screen.getByRole('button', { name: '設定' }))
    await screen.findByText('取引先と契約条件')
    expect(screen.queryByText(/test-key-shown-once/)).toBeNull()
  })

  it('承認上限の現在値を表示し、変更できる', async () => {
    const { calls } = await openSettings(makeState())
    const input = screen.getByDisplayValue('100000')
    fireEvent.change(input, { target: { value: '50000' } })
    fireEvent.click(screen.getByRole('button', { name: '上限を変更する' }))
    await waitFor(() => expect(postsTo(calls, '/api/settings/approval-limit')).toHaveLength(1))
    expect(postsTo(calls, '/api/settings/approval-limit')[0].body).toEqual(
      { approval_limit_yen: 50000 })
  })
})

// ---- ログアウト --------------------------------------------------------------

describe('ログアウト', () => {
  it('ログアウトAPIを呼んでログイン画面に戻る', async () => {
    const { calls } = await renderLoggedIn(makeState())
    fireEvent.click(screen.getByRole('button', { name: 'ログアウト' }))
    await screen.findByRole('button', { name: 'ログイン' })
    expect(postsTo(calls, '/api/logout')).toHaveLength(1)
    expect(postsTo(calls, '/api/logout')[0].headers['X-CSRF-Token']).toBe('test-csrf')
    expect(localStorage.getItem('banto_token')).toBeNull()
  })
})

// ---- 入力値・境界値・アクセシビリティ ---------------------------------------
// 決めた仕様（文書に明記がなかった点）:
// - 空白のみの入力は未入力として扱い、APIを呼ばずにエラーを出す
//   （差し戻し・保留解除の理由だけは、空のときと同じ既定の理由を使う）。
// - 金額は全角数字と桁区切りカンマを受け付け、半角の整数に直して送る。
// - 非数値・負数・小数・安全に表せない巨大な数は画面で弾く。
//   上限などの業務判定は従来どおりサーバーが行う。

async function openTab(state: State, tabName: string, readyText: string) {
  const result = await renderLoggedIn(state)
  fireEvent.click(screen.getByRole('button', { name: tabName }))
  await screen.findByText(readyText)
  return result
}

function expectAllInputsLabelled(container: HTMLElement) {
  const inputs = [...container.querySelectorAll('input')]
  expect(inputs.length).toBeGreaterThan(0)
  for (const input of inputs) {
    expect(input.labels?.length ?? 0).toBeGreaterThan(0)
  }
}

function expectAllButtonsNamed(container: HTMLElement) {
  const buttons = [...container.querySelectorAll('button')]
  expect(buttons.length).toBeGreaterThan(0)
  for (const button of buttons) {
    expect(button.tagName).toBe('BUTTON')
    expect(button.textContent?.trim()).toBeTruthy()
  }
}

describe('入力値: ログイン', () => {
  it('空のままではAPIを呼ばず、読み上げ可能なエラーを出す', async () => {
    const calls = installFetch(makeState())
    render(<App />)
    await screen.findByRole('button', { name: 'ログイン' })
    fireEvent.click(screen.getByRole('button', { name: 'ログイン' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('メールアドレスとパスワードを入力してください')
    expect(postsTo(calls, '/api/login')).toHaveLength(0)
  })

  it('空白のみ（全角空白を含む）も未入力として扱う', async () => {
    const calls = installFetch(makeState())
    render(<App />)
    await screen.findByRole('button', { name: 'ログイン' })
    fireEvent.change(screen.getByLabelText('メールアドレス'), { target: { value: '　 ' } })
    fireEvent.change(screen.getByLabelText('パスワード'), { target: { value: '   ' } })
    fireEvent.click(screen.getByRole('button', { name: 'ログイン' }))
    await screen.findByRole('alert')
    expect(postsTo(calls, '/api/login')).toHaveLength(0)
  })

  it('長い入力は切り捨てずにそのまま送り、失敗はalertで知らせる', async () => {
    const calls = installFetch(makeState({ loginOk: false }))
    render(<App />)
    await screen.findByRole('button', { name: 'ログイン' })
    const longEmail = `${'a'.repeat(500)}@example.com`
    const longPassword = 'p'.repeat(1000)
    fireEvent.change(screen.getByLabelText('メールアドレス'), { target: { value: longEmail } })
    fireEvent.change(screen.getByLabelText('パスワード'), { target: { value: longPassword } })
    fireEvent.click(screen.getByRole('button', { name: 'ログイン' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('メールアドレスまたはパスワードが違います')
    expect(postsTo(calls, '/api/login')[0].body).toEqual(
      { email: longEmail, password: longPassword })
  })

  it('メールの前後の空白は取り除いて送る', async () => {
    const calls = installFetch(makeState())
    render(<App />)
    await screen.findByRole('button', { name: 'ログイン' })
    fireEvent.change(screen.getByLabelText('メールアドレス'),
      { target: { value: '  demo@example.com  ' } })
    fireEvent.change(screen.getByLabelText('パスワード'), { target: { value: 'secret-pass' } })
    fireEvent.click(screen.getByRole('button', { name: 'ログイン' }))
    await screen.findByRole('button', { name: 'デモを実行する' })
    expect(postsTo(calls, '/api/login')[0].body).toEqual(
      { email: 'demo@example.com', password: 'secret-pass' })
  })
})

describe('入力値: 承認金額（上限超過時）', () => {
  const overLimitState = () => makeState({
    inbox: emptyInbox({ invoices: [invoice({ total_yen: 150000 })] }),
  })

  it.each(['', 'abc', '-1', '100.5', '9'.repeat(30)])(
    '不正な金額「%s」はAPIを呼ばずにエラーになる', async (value) => {
      const { calls } = await renderLoggedIn(overLimitState())
      fireEvent.change(screen.getByLabelText('承認金額（取引先A）'), { target: { value } })
      fireEvent.click(screen.getByRole('button', { name: '判子を押す' }))
      const alert = await screen.findByRole('alert')
      expect(alert.textContent).toContain('承認金額は0以上の整数')
      expect(postsTo(calls, '/api/invoices/1/approve')).toHaveLength(0)
    })

  it('全角数字は半角の整数に直して送る', async () => {
    const { calls } = await renderLoggedIn(overLimitState())
    fireEvent.change(screen.getByLabelText('承認金額（取引先A）'),
      { target: { value: '１５００００' } })
    fireEvent.click(screen.getByRole('button', { name: '判子を押す' }))
    await waitFor(() => expect(postsTo(calls, '/api/invoices/1/approve')).toHaveLength(1))
    expect(postsTo(calls, '/api/invoices/1/approve')[0].body).toEqual(
      { amount_input: 150000, reason: null })
  })

  it('桁区切りのカンマ付き金額も受け付ける', async () => {
    const { calls } = await renderLoggedIn(overLimitState())
    fireEvent.change(screen.getByLabelText('承認金額（取引先A）'),
      { target: { value: '150,000' } })
    fireEvent.click(screen.getByRole('button', { name: '判子を押す' }))
    await waitFor(() => expect(postsTo(calls, '/api/invoices/1/approve')).toHaveLength(1))
    expect(postsTo(calls, '/api/invoices/1/approve')[0].body).toEqual(
      { amount_input: 150000, reason: null })
  })
})

describe('入力値: 入金額', () => {
  const ledgerState = () => makeState({
    ledger: emptyLedger({
      invoices: [invoice({ status: 'issued', payment_status: 'unpaid' })],
    }),
  })

  it.each(['', '0', 'abc', '-100', '9'.repeat(30)])(
    '不正な入金額「%s」はAPIを呼ばずにエラーになる', async (value) => {
      const { calls } = await openTab(ledgerState(), '帳簿', '月の積み上がり')
      fireEvent.change(screen.getByLabelText('入金額（取引先A）'), { target: { value } })
      fireEvent.click(screen.getByRole('button', { name: '入金を記録する' }))
      const alert = await screen.findByRole('alert')
      expect(alert.textContent).toContain('入金額は1円以上の整数')
      expect(postsTo(calls, '/api/invoices/1/payment')).toHaveLength(0)
    })

  it('全角数字の入金額は半角の整数に直して送る', async () => {
    const { calls } = await openTab(ledgerState(), '帳簿', '月の積み上がり')
    fireEvent.change(screen.getByLabelText('入金額（取引先A）'),
      { target: { value: '５５０００' } })
    fireEvent.change(screen.getByLabelText('差額の理由（取引先A、ある場合）'),
      { target: { value: '   ' } })
    fireEvent.click(screen.getByRole('button', { name: '入金を記録する' }))
    await waitFor(() => expect(postsTo(calls, '/api/invoices/1/payment')).toHaveLength(1))
    const body = postsTo(calls, '/api/invoices/1/payment')[0].body!
    expect(body.amount_yen).toBe(55000)
    // 空白のみの差額理由は未入力（null）として送る
    expect(body.diff_reason).toBeNull()
  })
})

describe('入力値: 理由', () => {
  const warnState = () => makeState({
    inbox: emptyInbox({
      invoices: [invoice({ verdict: '要確認', reasons: [{ message: '未知の品目です' }] })],
    }),
  })

  it('要確認の理由が空白のみでは承認APIを呼ばない', async () => {
    const { calls } = await renderLoggedIn(warnState())
    fireEvent.change(screen.getByLabelText('要確認を承認する理由（取引先A）'),
      { target: { value: '　  ' } })
    fireEvent.click(screen.getByRole('button', { name: '判子を押す' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('要確認を承認する理由を入力してください')
    expect(postsTo(calls, '/api/invoices/1/approve')).toHaveLength(0)
  })

  it('理由の前後の空白は取り除いて送る', async () => {
    const { calls } = await renderLoggedIn(warnState())
    fireEvent.change(screen.getByLabelText('要確認を承認する理由（取引先A）'),
      { target: { value: '  口頭で合意済み  ' } })
    fireEvent.click(screen.getByRole('button', { name: '判子を押す' }))
    await waitFor(() => expect(postsTo(calls, '/api/invoices/1/approve')).toHaveLength(1))
    expect(postsTo(calls, '/api/invoices/1/approve')[0].body).toEqual(
      { amount_input: null, reason: '口頭で合意済み' })
  })

  it('差し戻しの理由が空白のみなら既定の理由を使う', async () => {
    const { calls } = await renderLoggedIn(warnState())
    fireEvent.change(screen.getByLabelText('要確認を承認する理由（取引先A）'),
      { target: { value: '   ' } })
    fireEvent.click(screen.getByRole('button', { name: '差し戻す' }))
    await waitFor(() => expect(postsTo(calls, '/api/invoices/1/return')).toHaveLength(1))
    expect(postsTo(calls, '/api/invoices/1/return')[0].body).toEqual({ reason: '見直しが必要' })
  })
})

describe('入力値: 取引先名・エージェント名・承認上限', () => {
  it.each(['', '   '])('取引先名「%s」では登録APIを呼ばない', async (value) => {
    const { calls } = await openTab(makeState(), '設定', '取引先と契約条件')
    fireEvent.change(screen.getByLabelText('取引先名'), { target: { value } })
    fireEvent.click(screen.getByRole('button', { name: '取引先と契約条件の候補を登録する' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('取引先名を入力してください')
    expect(postsTo(calls, '/api/clients')).toHaveLength(0)
  })

  it('注入文字列の取引先名は文字として表示され、要素として実行されない', async () => {
    const evil = '<script>alert(1)</script><img src=x onerror="alert(2)">'
    const { container } = await renderLoggedIn(makeState({
      inbox: emptyInbox({ invoices: [invoice({ client_name: evil })] }),
      clients: [{ id: 1, name: evil, terms_versions: [{}], confirmed_terms_version: 1 }],
    }))
    const heading = screen.getByRole('heading', { level: 3 })
    expect(heading.textContent).toContain(evil)
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
    // 設定画面の一覧でも同じく文字として表示される
    fireEvent.click(screen.getByRole('button', { name: '設定' }))
    await screen.findByText('取引先と契約条件')
    expect(screen.getByRole('heading', { level: 3 }).textContent).toContain(evil)
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
  })

  it('注入文字列の取引先名を登録するときも文字列のまま送る', async () => {
    const evil = '<script>alert(1)</script>'
    const { calls, container } = await openTab(makeState(), '設定', '取引先と契約条件')
    fireEvent.change(screen.getByLabelText('取引先名'), { target: { value: evil } })
    fireEvent.click(screen.getByRole('button', { name: '取引先と契約条件の候補を登録する' }))
    await waitFor(() => expect(postsTo(calls, '/api/clients')).toHaveLength(1))
    expect(postsTo(calls, '/api/clients')[0].body!.name).toBe(evil)
    expect(container.querySelector('script')).toBeNull()
  })

  it('エージェント名が空白のみでは登録APIを呼ばない', async () => {
    const { calls } = await openTab(makeState(), '設定', '取引先と契約条件')
    fireEvent.change(screen.getByLabelText('エージェント名'), { target: { value: '  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'エージェントを登録する' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('エージェント名を入力してください')
    expect(postsTo(calls, '/api/agents')).toHaveLength(0)
  })

  it.each(['abc', '-1', '9'.repeat(30)])(
    '不正な承認上限「%s」はAPIを呼ばずにエラーになる', async (value) => {
      const { calls } = await openTab(makeState(), '設定', '取引先と契約条件')
      fireEvent.change(screen.getByLabelText('承認上限（円）'), { target: { value } })
      fireEvent.click(screen.getByRole('button', { name: '上限を変更する' }))
      const alert = await screen.findByRole('alert')
      expect(alert.textContent).toContain('承認上限は0以上の整数')
      expect(postsTo(calls, '/api/settings/approval-limit')).toHaveLength(0)
    })

  it('承認上限は全角数字と0を受け付ける', async () => {
    const { calls } = await openTab(makeState(), '設定', '取引先と契約条件')
    fireEvent.change(screen.getByLabelText('承認上限（円）'), { target: { value: '５００００' } })
    fireEvent.click(screen.getByRole('button', { name: '上限を変更する' }))
    await waitFor(() => expect(postsTo(calls, '/api/settings/approval-limit')).toHaveLength(1))
    expect(postsTo(calls, '/api/settings/approval-limit')[0].body).toEqual(
      { approval_limit_yen: 50000 })
    fireEvent.change(screen.getByLabelText('承認上限（円）'), { target: { value: '0' } })
    fireEvent.click(screen.getByRole('button', { name: '上限を変更する' }))
    await waitFor(() => expect(postsTo(calls, '/api/settings/approval-limit')).toHaveLength(2))
    expect(postsTo(calls, '/api/settings/approval-limit')[1].body).toEqual(
      { approval_limit_yen: 0 })
  })
})

describe('境界値の表示', () => {
  it('金額0円・1円・大きな金額をカンマ付きで表示する', async () => {
    await renderLoggedIn(makeState({
      inbox: emptyInbox({
        invoices: [
          invoice({ id: 1, client_name: '零円先', total_yen: 0 }),
          invoice({ id: 2, client_name: '一円先', total_yen: 1 }),
          invoice({ id: 3, client_name: '大口先', total_yen: 99999999 }),
        ],
      }),
    }))
    expect(screen.getByRole('heading', { name: /零円先 0円/ })).toBeTruthy()
    expect(screen.getByRole('heading', { name: /一円先 1円/ })).toBeTruthy()
    expect(screen.getByRole('heading', { name: /大口先 99,999,999円/ })).toBeTruthy()
  })

  it('承認上限ちょうどでは金額入力欄が出ず、1円超えると出る', async () => {
    await renderLoggedIn(makeState({
      inbox: emptyInbox({
        approval_limit_yen: 100000,
        invoices: [
          invoice({ id: 1, client_name: 'ちょうど先', total_yen: 100000 }),
          invoice({ id: 2, client_name: '超過先', total_yen: 100001 }),
        ],
      }),
    }))
    const exact = screen.getByRole('heading', { name: /ちょうど先/ }).closest('article')!
    const over = screen.getByRole('heading', { name: /超過先/ }).closest('article')!
    expect(within(exact).queryByLabelText(/承認金額/)).toBeNull()
    expect(within(over).getByLabelText('承認金額（超過先）')).toBeTruthy()
  })

  it('承認待ち0件・捕まえた金額0円の空状態を表示する', async () => {
    const { container } = await renderLoggedIn(makeState())
    expect(screen.getByText('承認待ちはありません。')).toBeTruthy()
    const stats = within(container.querySelector('.stats') as HTMLElement)
    expect(stats.getAllByText('0件')).toHaveLength(2) // 承認待ちとFAIL
    expect(stats.getByText('0円')).toBeTruthy() // 捕まえた金額
    expect(stats.getByText('0回')).toBeTruthy() // 連続確認
  })

  it('帳簿の月次も0円と大きな金額をカンマ付きで表示する', async () => {
    await openTab(makeState({
      ledger: emptyLedger({
        monthly: [{ month: '2026-12', issued_yen: 99999999, paid_yen: 0 }],
        caught_yen: 0,
      }),
    }), '帳簿', '月の積み上がり')
    expect(screen.getByText('発行99,999,999円／入金0円')).toBeTruthy()
    expect(screen.getByText('捕まえた金額の合計: 0円')).toBeTruthy()
  })
})

describe('アクセシビリティ', () => {
  it('ログインの入力欄にlabelが紐付き、ボタンはsubmitボタンである', async () => {
    installFetch(makeState())
    const { container } = render(<App />)
    await screen.findByRole('button', { name: 'ログイン' })
    expect(screen.getByLabelText('メールアドレス')).toBeTruthy()
    expect(screen.getByLabelText('パスワード')).toBeTruthy()
    const button = screen.getByRole('button', { name: 'ログイン' }) as HTMLButtonElement
    expect(button.tagName).toBe('BUTTON')
    expect(button.type).toBe('submit')
    expectAllInputsLabelled(container)
    expectAllButtonsNamed(container)
  })

  it('承認箱の全入力欄にlabelが紐付き、全ボタンが名前を持つ', async () => {
    const { container } = await renderLoggedIn(makeState({
      inbox: emptyInbox({
        invoices: [invoice({ total_yen: 150000, verdict: '要確認',
          reasons: [{ message: '未知の品目です' }] })],
      }),
    }))
    expect(screen.getByLabelText('承認金額（取引先A）')).toBeTruthy()
    expect(screen.getByLabelText('要確認を承認する理由（取引先A）')).toBeTruthy()
    expectAllInputsLabelled(container)
    expectAllButtonsNamed(container)
  })

  it('帳簿の全入力欄にlabelが紐付き、全ボタンが名前を持つ', async () => {
    const { container } = await openTab(makeState({
      ledger: emptyLedger({
        invoices: [invoice({ status: 'issued', payment_status: 'unpaid' })],
      }),
    }), '帳簿', '月の積み上がり')
    expect(screen.getByLabelText('入金額（取引先A）')).toBeTruthy()
    expect(screen.getByLabelText('差額の理由（取引先A、ある場合）')).toBeTruthy()
    expectAllInputsLabelled(container)
    expectAllButtonsNamed(container)
  })

  it('設定の全入力欄にlabelが紐付き、全ボタンが名前を持つ', async () => {
    const { container } = await openTab(makeState(), '設定', '取引先と契約条件')
    expect(screen.getByLabelText('取引先名')).toBeTruthy()
    expect(screen.getByLabelText('エージェント名')).toBeTruthy()
    expect(screen.getByLabelText('承認上限（円）')).toBeTruthy()
    expectAllInputsLabelled(container)
    expectAllButtonsNamed(container)
  })

  it('判定は色だけでなくPASS・FAIL・要確認の文字でも分かる', async () => {
    await renderLoggedIn(makeState({
      inbox: emptyInbox({
        invoices: [
          invoice({ id: 1, client_name: '合格先', verdict: 'PASS' }),
          invoice({ id: 2, client_name: '不合格先', verdict: 'FAIL' }),
          invoice({ id: 3, client_name: '確認先', verdict: '要確認' }),
        ],
      }),
    }))
    expect(screen.getByText('PASS')).toBeTruthy()
    expect(screen.getByText('FAIL')).toBeTruthy()
    expect(screen.getByText('要確認')).toBeTruthy()
  })

  it('見出しはh1から順に並び、段階を飛ばさない', async () => {
    const { container } = await renderLoggedIn(makeState({
      inbox: emptyInbox({ invoices: [invoice()] }),
    }))
    const levels = [...container.querySelectorAll('h1, h2, h3, h4, h5, h6')]
      .map((h) => Number(h.tagName.slice(1)))
    expect(levels).toEqual([1, 2, 3])
    expect(screen.getByRole('heading', { level: 1, name: '番頭SaaS' })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2, name: '承認箱' })).toBeTruthy()
  })

  it('現在の画面のナビボタンだけにaria-currentが付く', async () => {
    await renderLoggedIn(makeState())
    expect(screen.getByRole('button', { name: '承認箱' }).getAttribute('aria-current')).toBe('page')
    expect(screen.getByRole('button', { name: '帳簿' }).getAttribute('aria-current')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '帳簿' }))
    await screen.findByText('月の積み上がり')
    expect(screen.getByRole('button', { name: '帳簿' }).getAttribute('aria-current')).toBe('page')
    expect(screen.getByRole('button', { name: '承認箱' }).getAttribute('aria-current')).toBeNull()
  })

  it('判子の表示はstatusとして読み上げ可能な形で出る', async () => {
    const state = makeState({ inbox: emptyInbox({ invoices: [invoice()] }) })
    state.onPost = (path) => {
      if (path === '/api/invoices/1/approve') state.inbox = emptyInbox()
    }
    await renderLoggedIn(state)
    fireEvent.click(screen.getByRole('button', { name: '判子を押す' }))
    const status = await screen.findByRole('status')
    expect(status.textContent).toBe('承認')
  })
})
