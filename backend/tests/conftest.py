"""テスト共通の初期化。

app を読み込む前に、一時DBとテスト用シークレットを環境変数へ入れる。
本番DBや実データには触れない。
"""
import os
import tempfile

os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/test.db")
os.environ.setdefault("BANTO_SECRET", "test-secret")

from app.models import init_db  # noqa: E402

init_db()
