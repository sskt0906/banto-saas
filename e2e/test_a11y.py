"""アクセシビリティの代替検査。

実スクリーンリーダー（Orca等）はこの環境に無く、表示装置も無いため未実施。
代わりに、axe-core の自動検査と Playwright のアクセシビリティツリー
（aria snapshot）で、ラベル・role・見出し順・フォーカス・
タッチターゲット寸法・コントラストを検証する。
実スクリーンリーダーでの読み上げ確認とは区別して記録すること。
"""
from pathlib import Path

from playwright.sync_api import expect

AXE_JS = Path(__file__).resolve().parents[1] / "frontend" / "node_modules" / "axe-core" / "axe.min.js"


def login(page, app_server):
    page.goto("/")
    page.get_by_label("メールアドレス").fill(app_server.email)
    page.get_by_label("パスワード").fill(app_server.password)
    page.get_by_role("button", name="ログイン").click()
    expect(page.get_by_role("button", name="デモを実行する")).to_be_visible()


def run_axe(page):
    page.add_script_tag(path=str(AXE_JS))
    return page.evaluate(
        """async () => {
            const res = await axe.run(document, {
                runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa'] }
            });
            return res.violations.map(v => ({
                id: v.id, impact: v.impact,
                nodes: v.nodes.map(n => n.target.join(' '))
            }));
        }"""
    )


def test_axe_no_violations_on_main_screens(page, app_server):
    login(page, app_server)
    page.get_by_role("button", name="デモを実行する").click()
    expect(page.locator("article.card", has_text="デモ取引先").first).to_be_visible()
    assert run_axe(page) == [], "承認箱でaxe違反"

    page.get_by_role("button", name="帳簿").click()
    expect(page.get_by_text("月の積み上がり")).to_be_visible()
    assert run_axe(page) == [], "帳簿でaxe違反"

    page.get_by_role("button", name="設定").click()
    expect(page.get_by_role("heading", name="取引先と契約条件")).to_be_visible()
    assert run_axe(page) == [], "設定でaxe違反"


def test_aria_snapshot_and_focus_order(page, app_server):
    login(page, app_server)
    page.get_by_role("button", name="デモを実行する").click()
    card = page.locator("article.card", has_text="デモ取引先").first
    expect(card).to_be_visible()

    # アクセシビリティツリーに、見出し・ボタン名・判定が文字で出る
    snapshot = page.locator("body").aria_snapshot()
    assert 'heading "番頭SaaS"' in snapshot
    assert 'button "判子を押す"' in snapshot
    assert "PASS" in snapshot

    # 見出しは h1 から順に現れ、段階を飛ばさない
    levels = page.evaluate(
        "Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,h6'))"
        ".map(h => Number(h.tagName[1]))"
    )
    assert levels and levels[0] == 1
    for prev, cur in zip(levels, levels[1:]):
        assert cur <= prev + 1, f"見出し順が飛んでいる: {levels}"

    # Tabでフォーカスが進み、判子ボタンへ到達できる
    page.keyboard.press("Tab")
    reached = False
    for _ in range(30):
        name = page.evaluate(
            "document.activeElement ? "
            "(document.activeElement.textContent || '').trim() : ''"
        )
        if "判子を押す" in name:
            reached = True
            break
        page.keyboard.press("Tab")
    assert reached, "Tab操作で判子ボタンへ到達できない"


def test_touch_targets_at_least_44px(page, app_server):
    login(page, app_server)
    page.get_by_role("button", name="デモを実行する").click()
    expect(page.locator("article.card", has_text="デモ取引先").first).to_be_visible()
    small = page.evaluate(
        """Array.from(document.querySelectorAll('button, input'))
            .filter(el => el.offsetParent !== null)
            .map(el => ({tag: el.tagName,
                         text: (el.textContent || el.placeholder || '').trim(),
                         h: el.getBoundingClientRect().height}))
            .filter(x => x.h < 44)"""
    )
    assert small == [], f"44px未満の操作部品: {small}"
