"""種データ初期化: python -m app.seed

デモ用アカウントと取引先、エージェントを作る。
パスワードは環境変数 BANTO_DEMO_PASSWORD、なければ生成して一度だけ表示する。
APIキーも一度だけ表示する。平文をファイルに書かない。
"""
import os
import secrets

from sqlalchemy import select

from .main import DEMO_TERMS, ensure_demo_agent
from .models import Agent, Client, SessionLocal, User, init_db
from .security import hash_password, make_api_key


def main():
    init_db()
    db = SessionLocal()
    email = os.environ.get("BANTO_DEMO_EMAIL", "demo@example.com")
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        password = os.environ.get("BANTO_DEMO_PASSWORD") or secrets.token_urlsafe(12)
        user = User(email=email, password_hash=hash_password(password),
                    approval_limit_yen=100000)
        db.add(user)
        db.flush()
        print(f"持主アカウントを作成しました: {email}")
        if not os.environ.get("BANTO_DEMO_PASSWORD"):
            print(f"生成したパスワード（この一度だけ表示）: {password}")
    else:
        print(f"持主アカウントは既にあります: {email}")

    client = db.scalar(select(Client).where(Client.user_id == user.id,
                                            Client.name == "デモ取引先"))
    if client is None:
        client = Client(user_id=user.id, name="デモ取引先",
                        terms_versions_json=[DEMO_TERMS], confirmed_terms_version=1)
        db.add(client)
        db.flush()
        print(f"取引先を作成しました: id={client.id}（品目WORK、単価5000円、税率10%）")

    ensure_demo_agent(db, user)
    agent = db.scalar(select(Agent).where(Agent.user_id == user.id,
                                          Agent.name == "実エージェント用"))
    if agent is None:
        key_id, plain, hashed = make_api_key()
        agent = Agent(user_id=user.id, name="実エージェント用",
                      key_id=key_id, api_key_hash=hashed)
        db.add(agent)
        db.flush()
        print(f"エージェント用APIキー（この一度だけ表示）: {plain}")
    db.commit()
    print("初期化が終わりました。")


if __name__ == "__main__":
    main()
