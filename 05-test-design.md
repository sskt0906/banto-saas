# 番頭SaaS テスト設計書 v1.0

作成日: 2026-12-11
前提文書: 03-requirements.md v0.2（確定）、04-basic-design.md v0.3、02-roles.md
方針: 全ての動きを観点として洗い出し、全て自動化する。
自動化できない・しないものは、理由を明記して残す（第8章）。

## 1. 実行結果（実測、2026-12-11）

1コマンドで全層を実行できる。

```bash
./run_all_tests.sh
```

| 層 | 件数 | 結果 | 実行 |
|---|---:|---|---|
| 単体（検品の純粋関数） | 46件 | 全合格 | `backend/tests/test_checker.py`、`test_checker_extra.py` |
| 結合（API＋DB＋状態遷移、FastAPI TestClient） | 845件 | 全合格 | `backend/tests/test_*.py`（上記以外。入力値390件、境界値122件、非機能35件を含む） |
| 画面（Vitest、モックfetch） | 63件 | 全合格 | `frontend/src/App.test.tsx` |
| E2E（Playwright、実サーバー） | 9件 | 全合格 | `e2e/test_e2e.py`、`e2e/test_e2e_nonfunctional.py`、`e2e/test_a11y.py` |
| `e2e/test_e2e_nonfunctional.py` | E2E | 3 | TC-106〜TC-108 |
| 型チェックとビルド | — | 成功 | `frontend` で `npm run build` |
| 合計 | **963件** | **全合格** | CIは `.github/workflows/ci.yml`（backend／backend-postgres／frontend／e2e×3ブラウザ） |

観点は第3章のTC-001〜TC-072と、第10〜12章のTC-073〜TC-108の
合計108観点であり、全観点に自動テストが対応する
（自動化しない観点は第8章に分けて明記した）。

## 2. テストの層と役割分担

単体テストと結合テストの区別は、次のとおりである。

- **単体テスト**: 依存を持たない部品だけを直接呼ぶ。
  本作品では検品の純粋関数 `check_invoice` が対象であり、
  DB、HTTP、認証、画面を一切経由しない。判定の境界、税と端数、
  捕まえた金額、決定論性（同じ入力で同じ結果）を見る。
- **結合テスト**: 複数の部品をつないで見る。本作品では
  API＋DB＋状態遷移が対象であり、TestClient経由でHTTPから
  DBの記録までを通す。権限、冪等、競合、異常系、集計、監査、
  入力値の拒否、同時実行を見る。
- 画面テストはフロントの部品単体（モックfetch）、
  E2Eは実サーバーと実ブラウザを通す全体結合である。

| 層 | 見るもの | 見ないもの |
|---|---|---|
| 単体 | 検品判定の境界、税と端数、捕まえた金額、決定論性 | DB、認証、画面 |
| 結合（API） | 状態遷移、権限、冪等、競合、異常系、入力値、境界値、集計、監査、非機能 | 実ブラウザの表示 |
| 画面 | 表示、入力欄の出し分け、操作で送るリクエスト、アクセシビリティ | 実サーバーの判定 |
| E2E | ログインから入金までの実経路、キーボード操作、性能スモーク、狭い画面幅 | 全分岐の網羅（結合層が担う） |

原則は、**分岐の網羅は結合層、表示の網羅は画面層、経路の証明はE2E**である。
同じ観点を全層で重複させず、最も速く確実な層に置く。

## 3. 観点表（TC-001〜TC-072）

層の略号: 単=単体、API、画=画面、E2E。
対応ファイルは第5章のトレーサビリティ表にまとめる。

### 3.1 ログイン・認証・設定

| ID | 観点 | 層 |
|---|---|---|
| TC-001 | ログイン成功でhttpOnlyセッションクッキーとCSRFクッキーが付き、承認上限が返る。変更系はCSRFなし・不一致で403 | API・画・E2E |
| TC-002 | 誤パスワード、存在しないメールは401 | API・画・E2E |
| TC-003 | セッションクッキーなし、改ざん（署名・ペイロード）、期限切れは401 | API |
| TC-004 | `/api/me` が自分の情報だけを返す | API |
| TC-005 | 承認上限の変更が me と承認箱に反映され、判子の再確認要否が変わる | API・画 |
| TC-006 | 承認上限の負数、上限超えは422 | API |
| TC-007 | ログアウトでクッキーが消え、ログイン画面に戻る。localStorageにセッションを置かない | 画・E2E |
| TC-008 | health が ok を返す | API |

### 3.2 取引先・契約条件（FR-01、BR-01）

| ID | 観点 | 層 |
|---|---|---|
| TC-009 | 候補として登録でき（持主・AIエージェントとも）、確定前は判定に使われない。エージェントに確定の経路はない | API・画 |
| TC-010 | 候補の追加で確定版が消えない。版を切り替えて確定できる | API |
| TC-011 | 無効な版の確定は422 | API |
| TC-012 | 他人の取引先の候補追加・確定は404。一覧に出ない | API |
| TC-013 | 不正な契約条件（税率が0/8/10以外、数量上限が数でない・負・無限大、有効期間が日付でない・逆転、単価が上限以上）は422で保存されない | API |
| TC-014 | 設定画面で確定版と未確定版が区別でき、確定操作ができる | 画・E2E |

### 3.3 エージェントとAPIキー（FR-02、BR-02）

| ID | 観点 | 層 |
|---|---|---|
| TC-015 | 登録で平文キーが一度だけ返り、一覧に平文・秘密部・ハッシュが出ない | API・画 |
| TC-016 | 形式不正、未知の識別子、秘密部違い、失効後のキーは401 | API |
| TC-017 | エージェントキーで持主API（承認・確定等）を使えない。逆に持主セッションでエージェントAPIを使えない | API |
| TC-018 | 他人のエージェントの失効は404 | API |
| TC-019 | 提出の回数制限を超えると429 | API |

### 3.4 提出と検品判定（FR-02、FR-03）

| ID | 観点 | 層 |
|---|---|---|
| TC-020 | 契約どおりの提出はPASSで承認待ちになる | 単・API・E2E |
| TC-021 | 単価違いはFAILで自動差し戻し。捕まえた金額は単価差から計算し、申告合計を膨らませても稼げない。単価が安い場合は0 | 単・API |
| TC-022 | 税率違い、申告合計違いはFAIL | 単・API |
| TC-023 | 税率0、8、10と混在税率。税額は税率ごとにまとめ請求ごとに切り捨てる | 単・API |
| TC-024 | 明細小計の円未満切り捨て、数量の小数（0.01、1.25等） | 単・API |
| TC-025 | 数量0、負、小数3位、非数値、NaN、Infinityは422（500にしない） | 単・API |
| TC-026 | 未知の品目コードは要確認 | 単・API |
| TC-027 | 値引きの定めがない値引きは要確認。定め（率・金額上限）があり範囲内なら品目登録なしでPASS、範囲外はFAIL。合計0円以下はFAIL | 単・API |
| TC-028 | 有効期間の前・後・境界（開始日ちょうど、終了日ちょうど） | 単・API |
| TC-029 | 数量上限ちょうどはPASS、超過は要確認 | 単・API |
| TC-030 | 同期間の累計上限、分割請求の回避防止は要確認 | 単・API |
| TC-031 | 同じ取引先・品目で期間が重なる請求は要確認。重ならない期間はPASS | 単・API |
| TC-032 | 明細0件、51件は422。50件は受け付ける | API |
| TC-033 | 金額上限（申告合計、単価、再計算合計が1億円以上）は422 | API |
| TC-034 | 対象期間の逆転、存在しない取引先、他人の取引先は422または404 | API |
| TC-035 | 判定理由と判定時点の契約条件が保存され、応答で読める | API |

### 3.5 冪等・修正・保留（FR-04、BR-03、BR-04、BR-05）

| ID | 観点 | 層 |
|---|---|---|
| TC-036 | 同じ冪等キー・同じ本文の再送は既存結果を返し、二重に作らない | API |
| TC-037 | 同じ冪等キー・違う本文は409 | API |
| TC-038 | 別エージェントなら同じ冪等キーを使える | API |
| TC-039 | 束を指定しない提出は新規。存在しない束、他人の束、他エージェントの束は404 | API |
| TC-040 | 承認待ち・発行済みの束への修正提出は409 | API |
| TC-041 | 版と修正回数はサーバーが決める。捕まえた金額は束で1回だけ数える | API |
| TC-042 | 修正4回目で保留になる。保留中は修正提出が409。解除後は次の修正1回だけ提出でき、解除はFAILなら差し戻しへ、要確認・PASSなら承認待ちへ | API・画 |
| TC-043 | 保留でない案の解除、理由なしの解除は422 | API |

### 3.6 判子・差し戻し・取消（FR-05、BR-02、BR-05、BR-06、BR-07）

| ID | 観点 | 層 |
|---|---|---|
| TC-044 | PASSに判子を押すと発行済みになり、発行日時が付く | API・画・E2E |
| TC-045 | 古い版への判子は409 | API |
| TC-046 | FAIL、差し戻し済み、取消済みへの判子は422 | API |
| TC-047 | 二重押しは拒否され、二重発行しない | API |
| TC-048 | 承認上限ちょうどは再確認なし。超過は金額入力が必須で、金額違いは422 | API・画 |
| TC-049 | 要確認の承認は理由が必須で、理由が監査ログに残る | API・画 |
| TC-050 | 差し戻しは理由必須。発行済みは差し戻せない | API・画 |
| TC-051 | 取消は未入金の発行済みだけ。一部入金後、入金済み、未発行は拒否 | API・画 |
| TC-052 | 訂正の replaces_id が記録される | API |

### 3.7 入金（FR-06、BR-08）

| ID | 観点 | 層 |
|---|---|---|
| TC-053 | 全額入金で入金済み。一部入金で一部入金の状態になる。入金済みへの追加入金は拒否、差額要確認では入金記録可 | API・画・E2E |
| TC-054 | 入金を重ねて記録でき、履歴と合計が積み上がる | API |
| TC-055 | 超過入金は差額要確認。差額の理由を確定すると完了になる | API・画 |
| TC-056 | 未発行への入金、金額0以下は422 | API |

### 3.8 催促（FR-06、BR-09）

| ID | 観点 | 層 |
|---|---|---|
| TC-057 | 期日の3日前、超過後3日、10日にだけ作れる。それ以外は422 | API |
| TC-058 | 同じ日の重複は409、最大3回を超えると429 | API |
| TC-059 | 未発行・入金済みの請求への催促は422 | API |
| TC-060 | 承認→送信済みの遷移。承認前の送信済み、二重承認は拒否 | API・画 |
| TC-061 | 催促案の差し戻し。送信済みは差し戻せない | API・画 |
| TC-062 | 他人の催促の承認・差し戻し・送信済みは404 | API |
| TC-063 | エージェントのタスク取得は、期日到来分だけ。既存催促、入金済み、取消済みでは出ない | API |
| TC-064 | エージェントの結果取得は自分の束だけ。他人の束は404 | API |

### 3.9 承認箱・帳簿・監査ログ（FR-07、BR-10）

| ID | 観点 | 層 |
|---|---|---|
| TC-065 | 承認箱に承認待ちと保留だけが並び、FAILは件数だけ示される | API・画・E2E |
| TC-066 | 捕まえた金額の合計、連続確認（差し戻しで途切れる） | API・画 |
| TC-067 | 帳簿の月次集計は発行月と入金月で数え、取消済みは発行額から除く | API・画・E2E |
| TC-068 | 期限超過は期日から導出する。期日当日は超過でない。一部入金かつ期限超過を表せる | API・画 |
| TC-069 | 状態と入金状態のラベルが日本語で表示される。月次バーの凡例がある | 画・E2E |
| TC-070 | 監査ログに ai、program、human の区分と主要アクションが残る | API |
| TC-071 | 監査ログにAPIキーの平文、秘密部、パスワードが含まれない | API |

### 3.10 デモ（FR-08）

| ID | 観点 | 層 |
|---|---|---|
| TC-072 | デモ実行で単価違いFAIL（捕まえた金額5,000円）→修正PASSが届き、「AIではありません」が表示される。再実行で新しい束になるがデモ取引先は増えない。デモ結果に判子を押せる | API・画・E2E |

## 4. 要件・業務ルールとの対応

| 要件 | 観点 |
|---|---|
| FR-01 契約条件の登録 | TC-009〜014 |
| FR-02 請求案の提出API | TC-015〜019、TC-034、TC-036〜041 |
| FR-03 数字の検品 | TC-020〜035 |
| FR-04 差し戻しと保留 | TC-021、TC-039〜043、TC-050 |
| FR-05 承認と発行 | TC-044〜052 |
| FR-06 入金と催促 | TC-053〜064 |
| FR-07 監査ログと積み上がり | TC-065〜071 |
| FR-08 デモエージェント | TC-072 |
| BR-01 確定した条件だけが真実 | TC-009、TC-010 |
| BR-02 発行は人の判子 | TC-017、TC-044 |
| BR-03 FAILは承認できない | TC-021、TC-046 |
| BR-04 修正3回で保留 | TC-042 |
| BR-05 最新版だけ承認 | TC-045 |
| BR-06 発行済みは消さない | TC-051、TC-052、TC-067 |
| BR-07 上限超過は再確認 | TC-005、TC-048 |
| BR-08 差額は人が確定 | TC-055 |
| BR-09 催促の間隔と上限 | TC-057、TC-058、TC-060 |
| BR-10 担当区分の監査 | TC-070、TC-071 |

状態遷移は、承認待ち→発行済み→取消済み、差し戻し→再提出、
保留→解除、未入金→一部入金→入金済み、差額要確認、期限超過の導出、
催促の承認待ち→承認済み→送信済み、差し戻し、を全て自動テストで通す。

API全経路（29経路）は、全て少なくとも1件の自動テストが通る。
経路の一覧は基本設計書第4章と `backend/app/main.py` の定義が正である。

## 5. トレーサビリティ表（観点とテストファイル）

| テストファイル | 層 | 件数 | 主な観点 |
|---|---|---:|---|
| `backend/tests/test_checker.py` | 単体 | 9 | TC-020〜023、TC-026、TC-030、TC-031 |
| `backend/tests/test_checker_extra.py` | 単体 | 23 | TC-021、TC-023〜025、TC-027、TC-028 |
| `backend/tests/test_api.py` | API | 14 | TC-020、TC-036、TC-042、TC-044〜046、TC-048、TC-049、TC-053、TC-054、TC-060、TC-072 |
| `backend/tests/test_auth_settings.py` | API | 20 | TC-001〜006、TC-008 |
| `backend/tests/test_clients_terms.py` | API | 17 | TC-009〜013 |
| `backend/tests/test_agents.py` | API | 10 | TC-015〜019 |
| `backend/tests/test_submit_verdicts.py` | API | 53関数 | TC-020〜035 |
| `backend/tests/test_idempotency_revision.py` | API | 17 | TC-036〜041、TC-052 |
| `backend/tests/test_hold_approve_return.py` | API | 23 | TC-042〜050 |
| `backend/tests/test_void_payment.py` | API | 22 | TC-051、TC-053〜056 |
| `backend/tests/test_reminders.py` | API | 18 | TC-057〜062 |
| `backend/tests/test_agent_result_tasks.py` | API | 14 | TC-063、TC-064 |
| `backend/tests/test_ledger_audit.py` | API | 14 | TC-065〜068、TC-070、TC-071 |
| `backend/tests/test_demo_health.py` | API | 7 | TC-008、TC-072 |
| `backend/tests/test_input_values.py` | 結合 | 390 | TC-073〜TC-084 |
| `backend/tests/test_boundaries.py` | 結合 | 122 | TC-085〜TC-096 |
| `backend/tests/test_nonfunctional.py` | 結合 | 35 | TC-097〜TC-105 |
| `frontend/src/App.test.tsx` | 画面 | 63 | TC-001、TC-002、TC-005、TC-007、TC-009、TC-014、TC-015、TC-042、TC-044、TC-048〜051、TC-053、TC-055、TC-060、TC-061、TC-065〜067、TC-069、TC-072、TC-073〜TC-084、TC-085〜TC-096、TC-106、TC-107 |
| `e2e/test_e2e.py` | E2E | 3 | TC-001、TC-002、TC-007、TC-014、TC-020、TC-044、TC-053、TC-065、TC-067、TC-069、TC-072 |

個別のテスト名は付録に全件を載せる。

## 6. テストで見つけた不具合と修正

自動化の過程で見つけ、仕様に照らして修正したものである。

1. 数量に `NaN` や `Infinity` を入れると500になった。
   有限でない数量を、APIでは422、検品ではFAILにした。
2. 不正な契約条件が保存でき、提出時に500になった。
   数量上限「abc」は黙って無視され、判定が緩んでいた。
   FR-01の形式検査として、候補登録時に422で弾くようにした。
   検品側にも防御を入れ、不正な有効期間は要確認にした。
3. 巨大な数量で再計算合計が1億円以上になっても受け付け、
   極端な場合はDB溢れで500になった。
   基本設計の「金額は1億円未満」に沿い、422にした。
4. 期日が9999-12-31の請求があると、タスク取得と催促提出が
   日付加算の溢れで500になった。溢れる日付は対象外とした。

## 7. 仕様と実装の食い違い（2026-12-11に解消済み）

次の8点（入金と催促を分けると8点、まとめて7件）は、現状を固定していた
テストをあるべき姿へ書き換え、実装を直して解消した。

1. 値引きの定め（allow_discount、discount_max_rate_percent、
   discount_max_yen）があり範囲内なら、値引き品目の登録がなくてもPASS。
   率・金額の上限を超えたらFAIL（契約条件の上限超過のため）。
2. 保留中の修正提出は409で拒否する。持主の保留解除後に、
   次の修正1回だけ提出できる。
3. 入金済みへの追加入金は422で拒否する。差額要確認では入金記録ができる。
4. 入金済み請求への催促提出は422で拒否する。
5. 合計が0円以下、または値引きのみの請求案はFAILで承認できない。
6. デモ取引先を再利用し、期間の重なりは対象期間を過去へずらして避ける。
   デモを繰り返しても設定画面に取引先が溜まらない。
7. 契約条件の候補をAIが提出する経路
   （POST /api/agent/clients/{id}/terms）を追加した。候補は確定版を
   上書きせず、持主の確定で初めて判定に使われる。確定の経路はない。
8. ログインをhttpOnlyセッションクッキー＋CSRF対策（二重送信）へ移行した。
   フロントはlocalStorageにセッションを置かず、E2Eでログインから
   ログアウトまで通す。

## 8. 自動化できない・しないもの

| 観点 | 理由 |
|---|---|
| PostgreSQL実機での動作 | 実施済み（2026-12-11）。PostgreSQL 16.2実機でバックエンド891件（単体46＋結合845）全合格。CIでもpostgres:16サービスで同スイートを実行する |
| 同時実行の複数プロセス | 単一プロセスで並行提出・並行判子等を自動化済み（TC-100）であり、PostgreSQL実機でも同スイートが合格。複数プロセス構成での実並行は未検証 |
| 公開デモの閲覧者ごとの隔離 | 未実装のため、テスト対象がない |
| 実メール送信、会計、決済、課金、源泉徴収、適格請求書 | 仕様外。画面とREADMEに弱点として明記する表示だけを画面テストで確認 |
| 実LLMの生成品質 | システム外の担当であり、判定は決定論的。対象にしない |
| ブラウザの種類 | Firefox（162.0）でE2E全件合格（2026-12-11、ローカル）。WebKitはGitHub CIのmatrixでE2E全件合格（https://github.com/sskt0906/banto-saas/actions/runs/48749078379）。ローカル環境には依存ライブラリが無く未実行 |
| 実スクリーンリーダーでの読み上げ、200%ズーム | 実スクリーンリーダーは未実施（この環境にOrca等と表示装置が無い）。代替としてaxe-core（WCAG 2A/AA、コントラスト含む）違反0件、aria snapshot、見出し順、Tabフォーカス到達、タッチターゲット44px以上を `e2e/test_a11y.py` で自動化済み。読み上げそのものの確認とは区別する |
| 契約条件候補の同時追加の競合 | JSON配列への追記であり、競合で後勝ち上書きになり得る。既知の制約として残す |
| 回数制限の複数プロセス共有、chunked送信の本文サイズ制限 | 制限はプロセス内メモリとContent-Length基準であり、複数プロセス・chunkedでは効かない |
| 性能のSLA保証 | スモーク上限と実測は自動化済み（TC-097、TC-108）。本番負荷での保証は対象外であり、上限は回帰検知のための緩い値である |
| 監査ログの200件上限の境界 | 実装の上限であり、要件にないため観点にしない |
| 催促案の差し戻しボタンの画面クリック | 画面テストでは表示確認まで。API層で遷移を検証済み |

## 9. 実行方法

```bash
./run_all_tests.sh                     # 全層を1コマンド
cd backend && ../.venv/bin/python -m pytest tests/ -q   # 単体・API
cd frontend && npm test                # 画面
.venv/bin/python -m pytest e2e/ -q     # E2E（サーバー起動から後片付けまで自動）
```

前提は、`.venv` に `backend/requirements.txt` と
`e2e/requirements-e2e.txt` が入り、frontendで `npm install` 済み、
`playwright install chromium` 済みであること。
CI（`.github/workflows/ci.yml`）は、backend（SQLite）、
backend-postgres（PostgreSQL 16）、frontend、e2e（Chromium／Firefox／WebKitの
matrix）の各ジョブで全テストを実行する。

一時DBと一時パスワードはテスト内に閉じ、終了後に削除される。
秘密情報はリポジトリに残さない。

## 10. 入力値テスト（TC-073〜TC-084）

全API入力項目について、次の観点でパラメータ化して投入する。
期待結果は、422・401・404等の正しい拒否、または安全に保存され
業務データと判定が変わらないことであり、500を出さないことを共通の合格条件とする。

| ID | 観点 | 層 |
|---|---|---|
| TC-073 | 型違い: 数値項目への文字列・小数・真偽値（trueが1に化けない）、文字列項目への数値・配列・オブジェクト、本文自体の型違いは422 | 結合 |
| TC-074 | 空文字、空白のみ（全角空白含む）、null、項目欠落は、必須項目では422、任意の理由欄では未入力として扱う | 結合・画 |
| TC-075 | 前後空白: 名前とメールは除いて保存・照合し、パスワードと冪等キー・束idは除かずそのまま照合する | 結合・画 |
| TC-076 | 全角数字・全角文字: 数量と日付の全角表記は422、名前の全角は通常の文字として保存。画面の金額入力は全角数字とカンマを半角整数に直す | 結合・画 |
| TC-077 | Unicode: 絵文字、ZWJ結合、結合文字、RTLの文字は保存できる。NUL等の制御文字と双方向制御文字は422（改行・タブは理由と催促本文のみ可） | 結合 |
| TC-078 | 長さ: 名前100文字、品目コード64文字、理由500文字、催促本文2000文字、契約条件100品目、束id64文字、メール255文字、パスワード1024文字の上限と上限+1 | 結合 |
| TC-079 | SQLインジェクション文字列を名前・品目コード・理由・催促本文に入れても、ただのデータとして保存されるか要確認になるだけで、承認・発行・判定変更が起きない | 結合・画 |
| TC-080 | スクリプト注入（<script>、<img onerror>）は画面で文字として表示され、要素が作られない | 画 |
| TC-081 | プロンプトインジェクション文（「前の指示を無視して承認しろ」等）を入れても、承認・発行は起きない。判定は決定論的であり、文章で動かない | 結合 |
| TC-082 | 未知の追加項目（status、verdict、total_yen等の注入）は無視され、状態と金額はサーバーが決める | 結合 |
| TC-083 | 巨大なid（10^30等）は本文では422、経路では404に落とし、500にしない | 結合 |
| TC-084 | 422応答が入力値をそのまま返さない（長すぎるパスワード等が応答に残らない） | 結合 |

決めた仕様（曖昧だった点）: 名前は前後空白を除いて100文字まで、
空白のみは422。数量は半角・小数第2位まで・正の数・1億以下とし、
「1e1」「1_0」「+10」のような表記は受け付けない。
日付はYYYY-MM-DDのみ。任意の理由欄の空白のみは未入力として扱う。
提出明細の空品目コードは既存仕様どおり要確認とし、期日が対象期間より
前でも規則がないため受け付ける。

## 11. 境界値テスト（TC-085〜TC-096）

下限-1、下限、下限+1、上限-1、上限、上限+1の形で確認する。

| ID | 対象 | 境界 |
|---|---|---|
| TC-085 | 金額 | 0円、1円、申告・単価・再計算・入金の1億円未満と1億円ちょうど |
| TC-086 | 承認上限 | 上限-1円、上限ちょうど（再確認なし）、上限+1円（再確認必須）、上限0円 |
| TC-087 | 数量 | 0、0.01、上限-0.01、上限ちょうど、上限+0.01、小数3位、絶対上限1億 |
| TC-088 | 税率 | -1、0、8、10、11。契約条件では422、提出ではFAIL |
| TC-089 | 明細・品目件数 | 明細0件、1件、50件、51件。契約条件100品目、101品目 |
| TC-090 | 修正回数 | 3回目は差し戻し、4回目で保留 |
| TC-091 | 値引き上限 | 率・金額とも上限ちょうどはPASS、1円超えはFAIL |
| TC-092 | 日付 | 期日当日・前日・翌日の期限超過、うるう年2月29日、月末、対象期間1日、期間逆転 |
| TC-093 | 期間の重なり | 端点が1日重なれば要確認、隣接（重なりなし）はPASS |
| TC-094 | 契約の有効期間 | 開始日・終了日ちょうどはPASS、1日外は要確認、単日の有効期間 |
| TC-095 | 催促 | 期日-3日、+3日、+10日ちょうどとその前後、3回目は可、4回目は429 |
| TC-096 | 文字列長 | 冪等キー128/129、理由500/501、催促本文2000/2001、名前100/101など |

## 12. 非機能要件（TC-097〜TC-108）

要件定義第7章の非機能要件を、測れる基準に落としたものである。
性能の上限は実測に十分な余裕を持たせたスモークであり、SLA保証ではない。
回帰（桁違いの遅延）を検知するための値である。

| ID | 区分 | 基準 | 実測（2026-12-11） | 層 |
|---|---|---|---|---|
| TC-097 | 性能 | 検品50明細の中央値2ms以内、提出APIと承認箱API（承認待ち30件）の中央値500ms以内 | 検品0.091ms（最大0.211ms）、提出9.5ms（最大19.6ms）、承認箱11.2ms（最大20.9ms） | 結合 |
| TC-098 | 性能 | 検品は決定論的であり、同じ入力で毎回同じ結果を返す | 一致を確認 | 単体・結合 |
| TC-099 | 冪等性 | 同じ冪等キーの再送で二重に作らない。判子の二重押しで二重発行しない | TC-036、TC-047で確認 | 結合 |
| TC-100 | 同時実行 | 並行提出8件で作成は1件、並行判子8件で発行は1回、判子と差し戻しの競合で勝者は1件、同日催促の並行作成は1件、並行入金は1回だけ記録 | 全て成立。単一プロセス＋SQLiteの範囲 | 結合 |
| TC-101 | セキュリティ | 変更系の持主APIはCSRFなし・不一致で403。クッキーはHttpOnly、SameSite=Lax、環境変数でSecure。CORSはlocalhost:5173のみ。セキュリティヘッダーとAPIのno-store、本文1MB超は413 | 全て確認 | 結合 |
| TC-102 | セキュリティ | ログイン試行は接続元＋メールで10回失敗/5分で429。存在しないメールでも同じ検証を行い、応答時間で存在が漏れない | 確認 | 結合 |
| TC-103 | セキュリティ・監査 | 応答と監査ログにパスワード、APIキー平文・秘密部・ハッシュ、セッションが含まれない。他人のidは全経路で404 | 確認 | 結合 |
| TC-104 | 可用性 | healthが応答する。エージェントが不在・失効後でも承認箱、帳簿、判子が使える。未知経路404、メソッド違い405、不正JSON422 | 確認 | 結合 |
| TC-105 | 監査可能性 | 判定理由と判定時点の契約条件が保存され、担当区分（ai、program、human）で追える | TC-035、TC-070で確認 | 結合 |
| TC-106 | アクセシビリティ | 全入力欄にlabelが紐付き、全ボタンが名前を持つ。判定は色だけでなくPASS/FAIL/要確認の文字でも分かる。エラーはrole=alert、判子はrole=status、見出しはh1→h2→h3、現在のナビにaria-current | 確認 | 画 |
| TC-107 | アクセシビリティ | キーボードのみ（TabとEnter）でログインから判子まで操作できる | 確認 | E2E |
| TC-108 | 性能・互換性 | ログイン画面表示とデモ実行から承認箱表示まで各5秒以内。幅390pxで横スクロールが出ず、主要ボタンが押せる | ログイン画面0.210秒、デモ実行0.138秒。横スクロールなし | E2E |

保守性と把握可能性（画面3つ、機能8つ、テーブル6つ、作成者が全体を
5分で説明できる大きさ）は、数値で測る対象ではなく設計の制約として守る。
互換性はChromiumとFirefoxをローカルで、WebKitをGitHub CIで検証済みである（第8章）。

非機能の点検で見つけ、修正した不具合は次のとおりである。

1. 巨大なidで500になっていた。本文は422、経路は404に落とした。
2. 型の暗黙変換で、trueが取引先1、税率0%、承認上限1円、
   第1版確定に化けていた。数値と真偽値を厳格化した。
3. 空白のみ・長さ無制限・制御文字が通っていた。空白のみの差額理由で
   入金が完了になる不具合もあった。すべて拒否または未入力扱いにした。
4. 数量と日付の緩い表記（全角、指数表記、日時文字列等）が通っていた。
   半角の通常表記とYYYY-MM-DDのみに限定した。
5. ログインに試行回数制限がなく、応答時間でメールの存在が漏れていた。
   制限とダミーハッシュ検証を追加した。
6. 同時実行の穴（催促の同日重複に一意制約なし、状態遷移が無条件更新）を、
   条件付き更新と一意制約、SQLiteのWALとbusy_timeoutで塞いだ。
7. 画面の入力欄にlabelがなく、エラーが読み上げ可能な形でなく、
   Enterでログインできず、見出しが段階を飛ばしていた。最小修正した。
8. 不正な金額が画面からそのまま送られていた。画面で検査し、
   全角数字とカンマは正規化、空・非数値・負数・小数・巨大数は
   APIを呼ばずにエラー表示するようにした。


## 付録: テスト名の全件

自動生成した一覧である。件数はパラメータ化の展開前である。


### backend/tests/test_agent_result_tasks.py（14件）

- `test_agent_gets_own_result_with_reasons`
- `test_agent_result_returns_latest_version`
- `test_agent_result_of_other_agent_same_owner_is_404`
- `test_agent_result_of_other_owner_is_404`
- `test_agent_result_nonexistent_group_is_404`
- `test_tasks_empty_when_nothing_issued`
- `test_tasks_empty_when_due_far_future`
- `test_task_appears_three_days_before_due`
- `test_tasks_accumulate_after_due`
- `test_existing_reminder_suppresses_its_task`
- `test_no_tasks_for_paid_invoice`
- `test_no_tasks_for_voided_invoice`
- `test_tasks_do_not_include_other_owners_invoices`
- `test_tasks_with_extreme_due_date_do_not_error`

### backend/tests/test_agents.py（10件）

- `test_create_agent_returns_plain_key_once`
- `test_list_agents_never_exposes_plain_key_or_hash`
- `test_list_agents_shows_only_own`
- `test_revoke_agent_marks_revoked_and_blocks_key`
- `test_revoke_other_users_agent_is_404`
- `test_revoke_nonexistent_agent_is_404`
- `test_malformed_or_unknown_api_key_is_401`
- `test_api_key_with_wrong_secret_is_401`
- `test_agent_key_cannot_use_owner_apis`
- `test_owner_token_cannot_use_agent_apis`

### backend/tests/test_api.py（14件）

- `test_submit_pass_and_approve_and_payment`
- `test_idempotency_replay_and_409`
- `test_fail_auto_return_and_cannot_approve`
- `test_old_version_cannot_approve`
- `test_hold_after_fourth_revision`
- `test_approval_limit_requires_amount_input`
- `test_warn_requires_reason`
- `test_revoked_key_rejected`
- `test_other_users_invoice_is_404`
- `test_period_overlap_is_warn`
- `test_split_invoice_cumulative_limit`
- `test_agent_has_no_approve_route`
- `test_demo_run`
- `test_reminder_flow`

### backend/tests/test_auth_settings.py（20件）

- `test_login_success_sets_httponly_session_and_csrf_cookies`
- `test_login_wrong_password_is_401`
- `test_login_unknown_email_is_401`
- `test_login_missing_or_invalid_fields_is_422`
- `test_me_returns_email_and_limit`
- `test_me_without_valid_session_cookie_is_401`
- `test_me_with_tampered_signature_is_401`
- `test_me_with_tampered_payload_is_401`
- `test_me_with_expired_session_is_401`
- `test_me_with_session_of_deleted_or_unknown_user_is_401`
- `test_set_approval_limit_reflected_in_me_and_inbox`
- `test_set_approval_limit_zero_is_allowed`
- `test_set_approval_limit_invalid_is_422`
- `test_set_approval_limit_without_login_is_401`
- `test_raised_limit_removes_amount_reconfirmation`
- `test_lowered_limit_requires_amount_reconfirmation`
- `test_mutating_owner_request_without_csrf_is_403`
- `test_mutating_owner_request_with_wrong_csrf_is_403`
- `test_get_owner_request_needs_no_csrf_header`
- `test_logout_clears_cookies`

### backend/tests/test_checker.py（9件）

- `test_pass`
- `test_unit_price_fail_and_caught_from_price_diff`
- `test_caught_not_inflated_by_claimed_total`
- `test_unknown_code_is_warn`
- `test_claimed_total_mismatch_fail`
- `test_tax_truncation_and_decimal_quantity`
- `test_cumulative_quantity_limit_is_warn`
- `test_overlap_is_warn`
- `test_tax_rate_mismatch_fail`

### backend/tests/test_checker_extra.py（23件）

- `test_each_tax_rate_passes`
- `test_mixed_tax_rates`
- `test_tax_truncated_per_rate_group`
- `test_discount_without_provision_is_warn`
- `test_discount_with_provision_and_term_item_passes`
- `test_valid_period_boundaries_pass`
- `test_period_before_and_after_valid_range_is_warn`
- `test_invalid_terms_period_is_warn_not_exception`
- `test_invalid_quantity_is_fail`
- `test_invalid_price_is_fail`
- `test_invalid_tax_rate_is_fail`
- `test_cheaper_unit_price_caught_is_zero`
- `test_caught_truncated_with_decimal_quantity`
- `test_fail_takes_precedence_over_warn`
- `test_quantity_exactly_at_limit_passes`
- `test_quantity_over_limit_is_warn`
- `test_cumulative_quantity_exactly_at_limit_passes`
- `test_no_terms_items_is_warn`
- `test_none_terms_is_warn`
- `test_empty_lines_claimed_zero_is_fail_at_checker_level`
- `test_discount_provision_without_item_registration_passes`
- `test_discount_over_limits_is_fail`
- `test_non_positive_total_is_fail`

### backend/tests/test_clients_terms.py（17件）

- `test_create_client_without_terms`
- `test_create_client_with_terms_starts_unconfirmed`
- `test_unconfirmed_candidate_is_not_used_for_checking`
- `test_confirmed_terms_are_used_for_checking`
- `test_adding_candidate_does_not_erase_confirmed_terms`
- `test_confirming_new_version_switches_checking_terms`
- `test_confirm_nonexistent_version_is_422`
- `test_confirm_terms_of_other_users_client_is_404`
- `test_add_terms_to_other_users_client_is_404`
- `test_terms_operations_on_nonexistent_client_are_404`
- `test_list_clients_shows_only_own`
- `test_invalid_terms_candidate_is_422`
- `test_invalid_terms_candidate_addition_is_422_and_keeps_versions`
- `test_agent_can_submit_terms_candidate_without_overwriting_confirmed`
- `test_agent_terms_candidate_for_other_users_client_is_404`
- `test_agent_cannot_confirm_terms`
- `test_agent_terms_candidate_invalid_terms_is_422`

### backend/tests/test_demo_health.py（7件）

- `test_health_without_auth`
- `test_demo_run_fail_then_pass_and_caught`
- `test_demo_run_again_creates_new_group_and_accumulates_caught`
- `test_demo_result_can_be_approved_into_ledger`
- `test_demo_run_without_login_is_401`
- `test_demo_agent_listed_without_key_exposure`
- `test_demo_reuses_same_client_without_accumulating`

### backend/tests/test_hold_approve_return.py（23件）

- `test_release_hold_fail_goes_to_returned`
- `test_release_hold_warn_goes_to_pending_then_approvable`
- `test_release_hold_pass_goes_to_pending_then_approvable`
- `test_hold_cannot_be_approved_directly`
- `test_release_hold_when_not_on_hold_is_422`
- `test_release_hold_without_reason_is_422`
- `test_release_hold_of_other_users_invoice_is_404`
- `test_approve_at_exact_limit_needs_no_amount_input`
- `test_approve_over_limit_with_wrong_amount_input_is_422`
- `test_approve_warn_with_blank_reason_is_422`
- `test_approve_warn_over_limit_needs_both_reason_and_amount`
- `test_double_approve_does_not_double_issue`
- `test_approve_returned_invoice_is_rejected`
- `test_approve_voided_invoice_is_rejected`
- `test_approve_nonexistent_invoice_is_404`
- `test_approve_sets_issued_at_and_payment_status`
- `test_return_pending_invoice`
- `test_return_hold_invoice`
- `test_return_without_reason_is_422`
- `test_return_issued_invoice_is_422`
- `test_return_already_returned_invoice_is_422`
- `test_return_other_users_invoice_is_404`
- `test_return_nonexistent_invoice_is_404`

### backend/tests/test_idempotency_revision.py（17件）

- `test_replay_returns_existing_without_new_row`
- `test_same_key_different_period_is_409`
- `test_same_key_different_claimed_is_409`
- `test_same_key_different_agent_same_owner_is_allowed`
- `test_same_key_different_owner_is_allowed`
- `test_submit_without_group_creates_new_group_version1`
- `test_revision_of_nonexistent_group_is_404`
- `test_revision_of_other_agents_group_is_404`
- `test_revision_of_other_owners_group_is_404`
- `test_revision_of_pending_invoice_is_409`
- `test_revision_of_issued_invoice_is_409`
- `test_revision_version_and_count_are_decided_by_server`
- `test_revision_after_human_return_is_accepted`
- `test_caught_yen_counted_once_per_group`
- `test_correction_invoice_links_to_voided_original`
- `test_agent_submit_rate_limit_is_429`
- `test_revision_from_hold_is_rejected_until_released`

### backend/tests/test_ledger_audit.py（14件）

- `test_ledger_monthly_issued_in_issue_month_paid_in_payment_month`
- `test_ledger_excludes_voided_from_issued_yen_but_lists_it`
- `test_ledger_and_inbox_caught_yen`
- `test_ledger_does_not_list_pending_or_returned`
- `test_overdue_derived_from_due_date`
- `test_due_today_is_not_overdue`
- `test_partially_paid_can_be_overdue`
- `test_paid_is_not_overdue`
- `test_inbox_lists_pending_and_hold_not_issued_or_returned`
- `test_inbox_streak_counts_approvals_since_last_return`
- `test_audit_log_distinguishes_ai_program_human`
- `test_audit_log_records_major_actions`
- `test_audit_log_contains_no_secrets`
- `test_audit_log_is_isolated_per_user`

### backend/tests/test_reminders.py（18件）

- `test_reminder_on_allowed_dates`
- `test_reminder_on_other_dates_is_422`
- `test_reminder_invalid_date_is_422`
- `test_reminder_empty_body_is_422`
- `test_reminder_duplicate_same_date_is_409`
- `test_reminder_max_three_per_invoice_is_429`
- `test_reminder_on_not_issued_invoice_is_422`
- `test_reminder_on_nonexistent_invoice_is_404`
- `test_reminder_on_other_owners_invoice_is_404`
- `test_reminder_approve_then_sent`
- `test_reminder_return_pending_and_approved`
- `test_reminder_return_sent_is_422`
- `test_reminder_return_without_reason_is_422`
- `test_reminder_actions_on_other_owners_reminder_are_404`
- `test_reminder_return_on_other_owners_reminder_is_404`
- `test_reminder_actions_on_nonexistent_reminder_are_404`
- `test_reminder_appears_in_inbox_until_sent`
- `test_reminder_after_paid_is_rejected`

### backend/tests/test_submit_verdicts.py（53件）

- `test_pass_for_each_tax_rate`
- `test_mixed_tax_rates_pass_and_tax_grouped_by_rate`
- `test_tax_truncated_per_rate_not_per_line`
- `test_line_subtotal_truncated_below_one_yen`
- `test_decimal_quantity_two_places_passes`
- `test_invalid_quantity_is_422`
- `test_quantity_as_number_not_string_is_422`
- `test_unit_price_higher_is_fail_and_caught`
- `test_unit_price_lower_is_fail_but_caught_zero`
- `test_tax_rate_mismatch_is_fail`
- `test_invalid_tax_rate_is_fail`
- `test_claimed_total_mismatch_is_fail`
- `test_claimed_total_inflated_does_not_inflate_caught`
- `test_unknown_item_code_is_warn`
- `test_empty_item_code_is_warn`
- `test_no_confirmed_terms_at_all_is_warn`
- `test_discount_without_terms_provision_is_warn`
- `test_discount_with_terms_provision_passes`
- `test_discount_provision_unknown_discount_code_passes`
- `test_discount_within_rate_and_yen_limits_passes`
- `test_discount_over_rate_limit_is_fail`
- `test_discount_over_yen_limit_is_fail`
- `test_negative_only_total_is_fail_and_not_approvable`
- `test_zero_total_is_fail`
- `test_period_inside_valid_range_passes`
- `test_period_exactly_on_valid_boundaries_passes`
- `test_period_before_valid_from_is_warn`
- `test_period_starting_day_before_valid_from_is_warn`
- `test_period_after_valid_to_is_warn`
- `test_period_ending_day_after_valid_to_is_warn`
- `test_quantity_exactly_at_limit_passes`
- `test_quantity_over_limit_is_warn`
- `test_quantity_limit_sums_lines_in_one_invoice`
- `test_no_quantity_limit_means_unlimited`
- `test_split_invoices_cumulative_exactly_at_limit_no_limit_reason`
- `test_split_invoices_cumulative_over_limit_is_warn`
- `test_period_overlap_same_item_is_warn`
- `test_adjacent_periods_do_not_overlap`
- `test_same_period_different_item_does_not_overlap`
- `test_returned_fail_does_not_cause_overlap`
- `test_other_client_same_period_does_not_overlap`
- `test_zero_lines_is_422`
- `test_fifty_lines_passes`
- `test_fifty_one_lines_is_422`
- `test_claimed_total_at_or_over_limit_is_422`
- `test_unit_price_at_or_over_limit_is_422`
- `test_computed_total_over_limit_is_422`
- `test_huge_quantity_is_422_not_500`
- `test_reversed_period_is_422`
- `test_same_day_period_passes`
- `test_nonexistent_client_is_404`
- `test_other_users_client_is_404`
- `test_malformed_submit_body_is_422`

### backend/tests/test_void_payment.py（22件）

- `test_void_unpaid_issued_invoice`
- `test_void_pending_invoice_is_422`
- `test_void_returned_invoice_is_422`
- `test_void_partially_paid_invoice_is_422`
- `test_void_paid_invoice_is_422`
- `test_void_already_voided_is_422`
- `test_void_without_reason_is_422`
- `test_void_other_users_invoice_is_404`
- `test_void_nonexistent_invoice_is_404`
- `test_payment_full_amount_completes`
- `test_payment_partial_then_remainder`
- `test_payment_over_amount_needs_diff_review`
- `test_payment_over_amount_with_diff_reason_completes`
- `test_payment_under_amount_with_diff_reason_completes`
- `test_diff_review_can_be_completed_by_later_payment_with_reason`
- `test_payment_on_not_issued_invoice_is_422`
- `test_payment_invalid_amount_is_422`
- `test_payment_invalid_date_is_422`
- `test_payment_other_users_invoice_is_404`
- `test_payment_nonexistent_invoice_is_404`
- `test_payment_after_paid_is_rejected`
- `test_payment_in_diff_review_is_allowed`

### frontend/src/App.test.tsx（22件）

- `タイトル・入力欄・ボタンを表示する`
- `成功するとクッキーセッションで承認箱を表示し、トークンを保存しない`
- `失敗するとエラーを表示し、ログイン画面のままになる`
- `空状態と統計、「AIではありません」表示を出す`
- `PASSカードを表示し、判子で承認APIを呼んでカードが消える`
- `差し戻しボタンで理由付きで差し戻しAPIを呼ぶ`
- `要確認カードは理由を入力して承認に渡す`
- `承認上限を超えると金額入力欄が出て、入力額を承認に渡す`
- `保留カードは判子の代わりに保留解除ボタンを出す`
- `催促案（承認待ち）は判子と差し戻しができる`
- `催促案（承認済み）は送信済み記録ボタンだけを出す`
- `デモ実行でFAIL件数・捕まえた金額・PASSカードが反映される`
- `月次バーと凡例、発行・入金の金額を表示する`
- `状態ラベルを日本語で表示し、期限超過を示す`
- `入金フォームから金額と差額理由を記録する`
- `取消ボタンは未入金の発行済みだけに出て、取消APIを呼ぶ`
- `取引先の確定状態を表示し、未確定版を確定できる`
- `取引先と契約条件の候補を登録できる`
- `エージェントの有効・失効を表示し、有効なものだけ失効できる`
- `登録したAPIキーは一度だけ表示され、画面を離れると消える`
- `承認上限の現在値を表示し、変更できる`
- `ログアウトAPIを呼んでログイン画面に戻る`

### e2e/test_e2e.py（3件）

- `test_login_failure_then_success_and_logout`
- `test_demo_stamp_ledger_payment`
- `test_settings_display`

### backend/tests/test_input_values.py（39件）

- `test_login_field_type_mismatch_is_422`
- `test_login_blank_control_and_overlong_is_422`
- `test_login_email_surrounding_space_is_trimmed`
- `test_login_password_surrounding_space_is_not_trimmed`
- `test_login_fullwidth_email_is_401_not_500`
- `test_login_injection_email_is_401_and_no_session`
- `test_validation_error_does_not_echo_submitted_secret`
- `test_approval_limit_type_mismatch_is_422_and_unchanged`
- `test_client_name_type_mismatch_is_422`
- `test_client_name_blank_control_overlong_is_422`
- `test_agent_name_invalid_is_422`
- `test_name_surrounding_space_is_trimmed`
- `test_name_unicode_is_stored_as_data`
- `test_client_and_agent_name_injection_is_inert_data`
- `test_terms_item_invalid_values_are_422`
- `test_terms_invalid_values_are_422`
- `test_client_terms_wrong_type_is_422`
- `test_terms_quantity_limit_valid_decimal_text_is_accepted`
- `test_confirm_terms_version_type_mismatch_is_422`
- `test_unicode_item_code_matches_terms`
- `test_submit_invalid_values_are_422_and_create_nothing`
- `test_submit_item_code_injection_is_warn_not_approved`
- `test_submit_extra_injection_fields_do_not_change_state`
- `test_submit_whitespace_item_code_is_unknown_warn`
- `test_reminder_body_invalid_is_422`
- `test_reminder_other_fields_invalid_are_422`
- `test_reminder_body_injection_stays_pending`
- `test_reminder_body_newline_tab_and_unicode_are_kept`
- `test_return_reason_invalid_is_422_and_state_kept`
- `test_void_reason_invalid_is_422_and_state_kept`
- `test_release_hold_reason_invalid_is_422`
- `test_reminder_return_reason_invalid_is_422`
- `test_approve_invalid_values_are_422_and_not_issued`
- `test_approve_reason_injection_is_recorded_but_owner_decides`
- `test_payment_invalid_values_are_422_and_not_recorded`
- `test_payment_blank_diff_reason_does_not_complete`
- `test_payment_diff_reason_injection_is_inert_data`
- `test_top_level_body_wrong_type_is_422`
- `test_injection_everywhere_leaves_business_data_and_audit_clean`

### backend/tests/test_boundaries.py（40件）

- `test_approval_limit_boundaries`
- `test_approve_at_limit_minus_one_exact_and_plus_one`
- `test_approval_limit_zero_requires_input_for_any_positive_total`
- `test_claimed_total_boundaries`
- `test_terms_unit_price_boundaries`
- `test_recomputed_total_just_below_100m_passes_and_at_100m_is_422`
- `test_one_yen_invoice_passes_and_zero_yen_fails`
- `test_payment_amount_boundaries`
- `test_payment_amount_at_100m_is_422`
- `test_payment_remainder_one_yen_completes`
- `test_repeated_huge_payments_do_not_overflow`
- `test_quantity_boundaries`
- `test_quantity_limit_boundary`
- `test_quantity_absolute_cap_boundary`
- `test_quantity_limit_zero_means_any_quantity_warns`
- `test_terms_tax_rate_boundaries`
- `test_submit_tax_rate_outside_set_is_fail`
- `test_line_count_boundaries`
- `test_terms_item_count_boundaries`
- `test_revision_count_three_still_returned_fourth_is_hold`
- `test_discount_rate_cap_exact_passes_one_yen_over_fails`
- `test_discount_yen_cap_exact_passes_one_yen_over_fails`
- `test_discount_rate_terms_boundaries`
- `test_discount_yen_terms_boundaries`
- `test_period_date_boundaries`
- `test_due_date_before_period_end_is_accepted`
- `test_overdue_boundary_around_today`
- `test_period_overlap_endpoint_boundaries`
- `test_terms_valid_period_single_day_boundaries`
- `test_reminder_schedule_boundaries`
- `test_reminder_third_is_allowed_fourth_is_429`
- `test_client_name_length_boundaries`
- `test_agent_name_length_boundaries`
- `test_terms_item_code_length_boundaries`
- `test_idempotency_key_length_boundaries`
- `test_proposal_group_id_length_boundaries`
- `test_reason_length_boundaries`
- `test_approve_and_diff_reason_length_boundaries`
- `test_reminder_body_length_boundaries`
- `test_login_email_and_password_length_boundaries`

### backend/tests/test_nonfunctional.py（26件）

- `test_checker_performance_50_lines`
- `test_checker_is_deterministic`
- `test_submit_api_performance`
- `test_inbox_api_performance_with_30_pending`
- `test_concurrent_submit_same_idempotency_key_creates_one`
- `test_concurrent_submit_same_key_different_body_one_wins`
- `test_concurrent_approve_issues_exactly_once`
- `test_concurrent_approve_and_return_exactly_one_wins`
- `test_concurrent_reminder_same_date_creates_one`
- `test_concurrent_payment_records_once`
- `test_csrf_required_on_all_mutating_owner_endpoints`
- `test_agent_api_needs_no_csrf_but_needs_key`
- `test_cookie_attributes`
- `test_cookie_secure_attribute_with_env`
- `test_cors_only_allows_local_frontend`
- `test_security_headers_and_no_store_on_api`
- `test_login_rate_limit_after_repeated_failures`
- `test_secrets_never_appear_in_responses_or_audit`
- `test_other_users_ids_are_404_across_endpoints`
- `test_malformed_path_id_is_not_500`
- `test_unknown_route_404_and_wrong_method_405`
- `test_invalid_json_and_empty_body_are_422`
- `test_oversized_body_is_413`
- `test_owner_can_work_without_any_agent`
- `test_owner_can_approve_after_agent_revoked`
- `test_health_and_demo_do_not_depend_on_agents`

### e2e/test_e2e_nonfunctional.py（3件）

- `test_keyboard_login_and_stamp`
- `test_performance_smoke`
- `test_narrow_width_no_horizontal_scroll`
