"""番頭SaaSのE2E: デモシナリオ（3分）をそのまま自動テストにしたもの。

サーバー起動・一時DB・一時パスワード・後片付けは conftest.py が行う。
実行: リポジトリ直下で `.venv/bin/python -m pytest e2e/ -q`
"""
from playwright.sync_api import expect


def login(page, app_server, password=None):
    page.goto("/")
    page.get_by_placeholder("メールアドレス").fill(app_server.email)
    page.get_by_placeholder("パスワード").fill(
        app_server.password if password is None else password)
    page.get_by_role("button", name="ログイン").click()


def test_login_failure_then_success_and_logout(page, app_server):
    # 失敗: エラーが出てログイン画面のまま
    login(page, app_server, password="wrong-password")
    expect(page.get_by_text("メールアドレスまたはパスワードが違います")).to_be_visible()
    expect(page.get_by_role("button", name="ログイン")).to_be_visible()

    # 成功: 承認箱が開く
    login(page, app_server)
    expect(page.get_by_role("button", name="デモを実行する")).to_be_visible()
    expect(page.get_by_text("デモはAIではありません。決められた手順で提出する台本です。")).to_be_visible()

    # セッションはhttpOnlyクッキー。JSからは読めず、localStorageにもない
    cookies = {c["name"]: c for c in page.context.cookies()}
    assert cookies["banto_session"]["httpOnly"] is True
    assert page.evaluate("localStorage.getItem('banto_token')") is None
    assert "banto_session" not in page.evaluate("document.cookie")

    # ログアウト: ログイン画面に戻り、クッキーが消える
    page.get_by_role("button", name="ログアウト").click()
    expect(page.get_by_role("button", name="ログイン")).to_be_visible()
    assert "banto_session" not in {c["name"] for c in page.context.cookies()}


def test_demo_stamp_ledger_payment(page, app_server):
    login(page, app_server)
    expect(page.get_by_text("承認待ちはありません。")).to_be_visible()

    # デモ実行: 単価5,500円がFAILで差し戻され、修正案5,000円がPASSで届く
    page.get_by_role("button", name="デモを実行する").click()
    stats = page.locator(".stats")
    expect(stats).to_contain_text("差し戻し済みFAIL")
    expect(stats).to_contain_text("1件")
    expect(stats).to_contain_text("捕まえた金額")
    expect(stats).to_contain_text("5,000円")
    card = page.locator("article.card", has_text="デモ取引先")
    expect(card).to_contain_text("55,000円")
    expect(card).to_contain_text("PASS")

    # 判子を押して発行する
    card.get_by_role("button", name="判子を押す").click()
    expect(page.get_by_text("承認待ちはありません。")).to_be_visible()
    expect(stats).to_contain_text("連続確認")
    expect(stats).to_contain_text("1回")

    # 帳簿に発行済み・未入金で積み上がる
    page.get_by_role("button", name="帳簿").click()
    expect(page.get_by_text("月の積み上がり")).to_be_visible()
    expect(page.get_by_text("発行55,000円／入金0円")).to_be_visible()
    ledger_card = page.locator("article.card", has_text="デモ取引先")
    expect(ledger_card).to_contain_text("状態: 発行済み／入金: 未入金")

    # 入金を記録すると入金済みになり、月の入金にも積み上がる
    ledger_card.get_by_placeholder("入金額").fill("55000")
    ledger_card.get_by_role("button", name="入金を記録する").click()
    expect(ledger_card).to_contain_text("入金: 入金済み")
    expect(page.get_by_text("発行55,000円／入金55,000円")).to_be_visible()
    expect(ledger_card.get_by_role("button", name="入金を記録する")).to_have_count(0)


def test_settings_display(page, app_server):
    login(page, app_server)
    page.get_by_role("button", name="設定").click()

    # 取引先と契約条件（種データ。デモ実行で増えた取引先と区別して見る）
    expect(page.get_by_role("heading", name="取引先と契約条件")).to_be_visible()
    seed_client = page.locator("article.card", has_text="デモ取引先")
    expect(seed_client).to_contain_text("確定版: 1")
    expect(seed_client).to_contain_text("第1版は確定済みです。")

    # エージェント（デモと実エージェント用）
    expect(page.get_by_text("デモエージェント（台本）（デモ）")).to_be_visible()
    expect(page.get_by_text("実エージェント用")).to_be_visible()

    # 承認の上限（初期値10万円）
    expect(page.get_by_text("承認の上限")).to_be_visible()
    # 設定画面の入力欄は 取引先名・エージェント名・上限 の順
    expect(page.locator("section input").nth(2)).to_have_value("100000")
