# 番頭SaaS（仮称）

AIエージェントを持つ個人事業主のための、承認と検品のSaaSです。
ポートフォリオ作品であり、実LLMも実メール送信も組み込んでいません。

**AIは提案まで、プログラムは判定まで、人は決定まで。**

- AIエージェントは、請求案と催促文をAPIで提出します。発行はできません。
- プログラムは、明細を契約条件と照合し、PASS、FAIL、要確認を返します。
  判定するのはAIではなく、決定論的な純粋関数です。
- 持主は、承認箱で判子を押して決定します。FAILの案は承認できません。

設計の経緯は文書にあります。要件定義は `03-requirements.md`（v0.2確定）、
基本設計は `04-basic-design.md`（v0.3、異常24件の点検と修正を含む）、
テスト設計は `05-test-design.md`（観点108件、入力値・境界値・非機能を含む全て自動化）です。

## 構成

- バックエンド: Python、FastAPI、SQLAlchemy。SQLiteで動作し、
  `DATABASE_URL` でPostgreSQLに切り替えられます。テーブルは6つです
  （users、agents、clients、invoices、reminders、audit_logs）。
- フロントエンド: React、TypeScript、Vite。画面は承認箱、帳簿、設定の3つと
  ログインです。
- ログインはhttpOnlyセッションクッキー（SameSite=Lax）で、
  変更系の持主APIにはCSRFトークン（クッキーとX-CSRF-Tokenヘッダーの
  二重送信）を要求します。本番では `BANTO_COOKIE_SECURE=1` で
  Secure属性を付けてください。

## 起動方法

バックエンド:

```bash
cd backend
python3 -m venv ../.venv
../.venv/bin/pip install -r requirements.txt
BANTO_SECRET=change-me ../.venv/bin/python -m app.seed
BANTO_SECRET=change-me ../.venv/bin/uvicorn app.main:app --port 8000
```

種データ初期化（`app.seed`）は、持主アカウント、取引先、エージェントを
作ります。パスワードは環境変数 `BANTO_DEMO_PASSWORD` で指定するか、
生成して一度だけ表示します。APIキーも一度だけ表示します。
平文をファイルには書きません。

フロントエンド:

```bash
cd frontend
npm install
npm run dev   # http://localhost:5173
```

## デモ手順（3分）

1. 種データで作ったアカウントでログインします。
2. 承認箱で「デモを実行する」を押します。
   デモはAIではありません。決められた手順で提出する台本です。
3. 単価5,500円の請求案がFAILになり、捕まえた金額5,000円が積み上がります。
   修正案5,000円がPASSで承認箱に届きます。
4. 判子を押して発行し、帳簿で入金を記録します。

実エージェントからは、設定画面で発行したAPIキーを使い、
`POST /api/agent/invoices` へ請求案を提出できます。
契約条件の候補も `POST /api/agent/clients/{id}/terms` で提出できますが、
候補は確定版を上書きせず、持主が確定して初めて判定に使われます。
承認、発行、契約条件の確定、設定変更の経路はエージェント用APIにありません。
デモ取引先は再利用されるため、デモを繰り返しても設定画面に溜まりません。

## テスト

全ての動きを観点化し、全て自動化しています。設計は `05-test-design.md` です。

```bash
./run_all_tests.sh                     # 全層を1コマンド
cd backend && ../.venv/bin/python -m pytest tests/ -q   # 単体46件・結合845件
cd frontend && npm test                # 画面テスト 63件
.venv/bin/python -m pytest e2e/ -q     # E2E 6件（サーバー起動から自動）
cd frontend && npm run build           # 型チェックとビルド
```

合計963件が合格しています（2026-12-11実測）。
単体は検品の純粋関数だけを直接呼び、結合はAPI＋DB＋状態遷移を通します。
入力値（型違い、空、長さ、注入文字列、Unicode、全角半角）、
境界値（金額・数量・税率・件数・回数・日付・文字列長の上下限±1）、
非機能（性能スモーク、同時実行、CSRFとクッキー属性、可用性、
アクセシビリティ、狭い画面幅）も自動化しています。
性能の実測は、検品50明細の中央値0.091ms、提出APIの中央値9.5ms、
承認箱APIの中央値11.2msです。上限は回帰検知のためのスモークであり、
SLA保証ではありません。
CI（`.github/workflows/ci.yml`）は、backend（SQLite）、backend-postgres
（PostgreSQL 16）、frontend、e2e（Chromium／Firefox／WebKit）の各ジョブで
全テストを実行します。PostgreSQL 16.2実機ではバックエンド891件、
FirefoxではE2E全件の合格をローカルでも確認済みです。
実スクリーンリーダーでの読み上げは未実施であり、代わりにaxe-coreの
自動検査（違反0件）とアクセシビリティツリーの確認を自動化しています。

## 正直な弱点

- 源泉徴収と適格請求書（インボイス）の登録番号は対象外です。
  個人事業主の請求では無視できないため、扱えるように見せていません。
- 実メールの送信は行いません。催促は持主が外部で送り、
  送信済みを記録するだけです。
- 会計、確定申告、決済代行、複数人利用、課金は入れていません。
- 検品できるのは、確定した契約条件との一致だけです。
  契約条件そのものの誤りは見つけられません。
- 実スクリーンリーダーでの読み上げは未実施です。代替の自動検査で
  確認した範囲とは区別しています。
- 公開デモの閲覧者ごとの隔離は未実装です。公開する場合は、
  一時アカウントの分離と自動削除が必要です。

## ライセンス

未定です。
