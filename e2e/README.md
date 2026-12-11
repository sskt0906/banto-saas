# E2Eテスト

デモシナリオ（ログイン、デモ実行、判子、帳簿、入金、設定、ログアウト）を
Playwright（Python）で自動実行します。

## 前提

- バックエンドの依存が入った `.venv`（リポジトリ直下）
- `frontend/` で `npm install` 済み
- Chromium: `.venv/bin/python -m playwright install chromium`
  （E2E用依存は `e2e/requirements-e2e.txt`）

## 実行（1コマンド）

リポジトリ直下で次を実行します。サーバー起動から後片付けまで自動です。

```bash
.venv/bin/python -m pytest e2e/ -q
```

## 仕組み

- 一時ディレクトリに一時DBを作り、種データを入れます。
  パスワードと秘密鍵は実行ごとに生成し、表示も保存もせず、
  終了後に一時ディレクトリごと削除します。
- バックエンド（uvicorn）とフロントエンド配信は、どちらも
  空きポートを自動で選んで起動し、終了後に停止します。
- フロントエンドは `npm run build` した `dist` を配信し、
  `/api` だけをバックエンドへ中継します。
