#!/usr/bin/env bash
# 全テストを1コマンドで実行する: ./run_all_tests.sh
# 前提: .venv に backend/requirements.txt と e2e/requirements-e2e.txt、
#       frontend で npm install 済み、playwright install chromium 済み。
set -euo pipefail
cd "$(dirname "$0")"

echo "== バックエンド（単体・API） =="
(cd backend && ../.venv/bin/python -m pytest tests/ -q)

echo "== フロントエンド（画面テスト） =="
(cd frontend && npm test)

echo "== フロントエンド（型チェックとビルド） =="
(cd frontend && npm run build)

echo "== E2E（Playwright） =="
.venv/bin/python -m pytest e2e/ -q

echo "全テスト合格"
