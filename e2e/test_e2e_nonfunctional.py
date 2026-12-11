"""番頭SaaSのE2E（非機能）: キーボード操作・性能スモーク・画面幅の境界。

実行: リポジトリ直下で `.venv/bin/python -m pytest e2e/ -q`
各テストはデモで作った承認待ちを判子で片付けて終わるので、
実行順序や他のテストの状態に依存しない。
"""
import time

from playwright.sync_api import expect

# 性能スモークの上限。数値目標は未確定（05-test-design.md 第8章）なので、
# 「明らかに遅い」ことだけを捕まえる緩い上限にする。
LOGIN_SCREEN_LIMIT_SEC = 5.0
DEMO_TO_INBOX_LIMIT_SEC = 5.0


def login(page, app_server):
    page.goto("/")
    page.get_by_label("メールアドレス").fill(app_server.email)
    page.get_by_label("パスワード").fill(app_server.password)
    page.get_by_role("button", name="ログイン").click()
    expect(page.get_by_role("button", name="デモを実行する")).to_be_visible()


def focused_descriptor(page):
    """いまフォーカスされている要素を、文字で判別できる形で返す。"""
    return page.evaluate(
        """() => {
          const el = document.activeElement;
          if (!el) return '';
          return [el.tagName, el.getAttribute('placeholder') || '',
                  (el.textContent || '').trim()].join('|');
        }"""
    )


def tab_until(page, predicate, max_tabs=25):
    """Tabを押しながら、条件に合う要素へフォーカスが来るまで進める。"""
    for _ in range(max_tabs):
        page.keyboard.press("Tab")
        if predicate(focused_descriptor(page)):
            return True
    return False


def test_keyboard_login_and_stamp(page, app_server):
    page.goto("/")
    expect(page.get_by_role("button", name="ログイン")).to_be_visible()

    # Tabでメール→パスワード→ログインボタンへ到達し、Enterでログインする
    assert tab_until(page, lambda d: d.startswith("INPUT|メールアドレス")), \
        "Tabでメールアドレス入力欄へ到達できません"
    page.keyboard.type(app_server.email)
    assert tab_until(page, lambda d: d.startswith("INPUT|パスワード")), \
        "Tabでパスワード入力欄へ到達できません"
    page.keyboard.type(app_server.password)
    assert tab_until(page, lambda d: d == "BUTTON||ログイン"), \
        "Tabでログインボタンへ到達できません"
    page.keyboard.press("Enter")
    expect(page.get_by_role("button", name="デモを実行する")).to_be_visible()

    # デモ実行もキーボードで押す
    assert tab_until(page, lambda d: d == "BUTTON||デモを実行する"), \
        "Tabでデモ実行ボタンへ到達できません"
    page.keyboard.press("Enter")
    card = page.locator("article.card", has_text="デモ取引先")
    expect(card).to_contain_text("PASS")

    # 判子ボタンへキーボードで到達して押す
    assert tab_until(page, lambda d: d == "BUTTON||判子を押す"), \
        "Tabで判子ボタンへ到達できません"
    page.keyboard.press("Enter")
    expect(page.get_by_text("承認待ちはありません。")).to_be_visible()


def test_performance_smoke(page, app_server):
    # ログイン画面の表示まで
    start = time.perf_counter()
    page.goto("/")
    expect(page.get_by_role("button", name="ログイン")).to_be_visible()
    login_screen_sec = time.perf_counter() - start
    print(f"\n[性能] ログイン画面表示: {login_screen_sec:.3f}秒"
          f"（上限 {LOGIN_SCREEN_LIMIT_SEC:.0f}秒）")
    assert login_screen_sec < LOGIN_SCREEN_LIMIT_SEC

    page.get_by_label("メールアドレス").fill(app_server.email)
    page.get_by_label("パスワード").fill(app_server.password)
    page.get_by_role("button", name="ログイン").click()
    expect(page.get_by_text("承認待ちはありません。")).to_be_visible()

    # デモ実行から、承認箱にPASSカードが出るまで
    start = time.perf_counter()
    page.get_by_role("button", name="デモを実行する").click()
    card = page.locator("article.card", has_text="デモ取引先")
    expect(card).to_contain_text("PASS")
    expect(page.locator(".stats")).to_contain_text("捕まえた金額")
    demo_sec = time.perf_counter() - start
    print(f"[性能] デモ実行から承認箱表示: {demo_sec:.3f}秒"
          f"（上限 {DEMO_TO_INBOX_LIMIT_SEC:.0f}秒）")
    assert demo_sec < DEMO_TO_INBOX_LIMIT_SEC

    # 後片付け: 判子を押して承認待ちを空に戻す
    card.get_by_role("button", name="判子を押す").click()
    expect(page.get_by_text("承認待ちはありません。")).to_be_visible()


def test_narrow_width_no_horizontal_scroll(page, app_server):
    page.set_viewport_size({"width": 390, "height": 844})

    def assert_no_horizontal_scroll(where):
        widths = page.evaluate(
            """() => ({
              scroll: document.documentElement.scrollWidth,
              client: document.documentElement.clientWidth,
              bodyScroll: document.body.scrollWidth,
            })"""
        )
        assert widths["scroll"] <= widths["client"] + 1, f"{where}: {widths}"
        assert widths["bodyScroll"] <= widths["client"] + 1, f"{where}: {widths}"

    def assert_button_fits_and_clickable(locator, where):
        box = locator.bounding_box()
        assert box is not None, f"{where}: ボタンの位置が取れません"
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390 + 1, \
            f"{where}: ボタンが画面幅からはみ出しています {box}"

    # ログイン画面（390px）
    page.goto("/")
    expect(page.get_by_role("button", name="ログイン")).to_be_visible()
    assert_no_horizontal_scroll("ログイン画面")
    assert_button_fits_and_clickable(
        page.get_by_role("button", name="ログイン"), "ログイン画面")

    page.get_by_label("メールアドレス").fill(app_server.email)
    page.get_by_label("パスワード").fill(app_server.password)
    page.get_by_role("button", name="ログイン").click()
    expect(page.get_by_role("button", name="デモを実行する")).to_be_visible()
    assert_no_horizontal_scroll("承認箱（空）")
    assert_button_fits_and_clickable(
        page.get_by_role("button", name="デモを実行する"), "承認箱（空）")

    # デモ実行後、カードと判子ボタンも幅に収まり、押せる
    page.get_by_role("button", name="デモを実行する").click()
    card = page.locator("article.card", has_text="デモ取引先")
    expect(card).to_contain_text("PASS")
    assert_no_horizontal_scroll("承認箱（カードあり）")
    stamp = card.get_by_role("button", name="判子を押す")
    assert_button_fits_and_clickable(stamp, "承認箱（カードあり）")
    stamp.click()
    expect(page.get_by_text("承認待ちはありません。")).to_be_visible()

    # 帳簿と設定も横スクロールが出ない
    page.get_by_role("button", name="帳簿").click()
    expect(page.get_by_text("月の積み上がり")).to_be_visible()
    assert_no_horizontal_scroll("帳簿")
    page.get_by_role("button", name="設定").click()
    expect(page.get_by_role("heading", name="取引先と契約条件")).to_be_visible()
    assert_no_horizontal_scroll("設定")
