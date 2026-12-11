"""番頭SaaS バックエンド。

AIは提案まで、プログラムは判定まで、人は決定まで。
エージェント用APIには承認・発行・設定変更の経路を作らない。
"""
from __future__ import annotations

import os
import re
import secrets
import time
import unicodedata
import uuid
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import (BaseModel, BeforeValidator, Field,
                      field_validator, model_validator)
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .checker import check_invoice
from .models import (Agent, AuditLog, Client, Invoice, Reminder, User,
                     get_db, init_db, utcnow)
from .security import (canonical_body_hash, hash_password, make_api_key,
                       make_token, parse_token, verify_api_key,
                       verify_password)

from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_app):
    init_db()
    yield


app = FastAPI(title="番頭SaaS", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"],
                   allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

MAX_BODY_BYTES = 1_000_000


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    # 巨大な本文は解析前に断る（正規の最大入力でも1MBに遠く及ばない）
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_BODY_BYTES:
        return Response(status_code=413, content='{"detail":"本文が大きすぎます"}',
                        media_type="application/json")
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(RequestValidationError)
async def _validation_error(_request: Request, exc: RequestValidationError):
    # 既定の422は入力値をそのまま返す。パスワード等を応答やログに残さない
    detail = [{"type": e.get("type"), "loc": e.get("loc"), "msg": e.get("msg")}
              for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})


SESSION_COOKIE = "banto_session"
CSRF_COOKIE = "banto_csrf"
SESSION_TTL = 60 * 60 * 12


# ---------- 共通 ----------

def audit(db, user_id, actor_type, actor_id, action, target_type, target_id, detail=None):
    db.add(AuditLog(user_id=user_id, actor_type=actor_type, actor_id=actor_id,
                    action=action, target_type=target_type, target_id=target_id,
                    detail_json=detail or {}))


# ---------- 入力検証の共通規則 ----------
# 型は厳格に見る。数値項目に文字列・真偽値・小数を渡しても変換しない。
# 文字列は前後空白を取り除いて保存し、空白のみ・制御文字・双方向制御文字は断る。
# 絵文字・結合文字・RTLの文字そのものは通常の文字として受け付ける。

MAX_ID = 2**63 - 1  # SQLite INTEGER の上限。これを超えるidで500にしない
StrictInt = Annotated[int, Field(strict=True)]
IdInt = Annotated[int, Field(strict=True, ge=1, le=MAX_ID)]
MoneyInt = Annotated[int, Field(strict=True, gt=-100_000_000, lt=100_000_000)]

_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_DECIMAL_RE = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,6})?")
_QUANTITY_RE = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,2})?")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class In(BaseModel):
    """入力モデル共通。未知の項目は無視する（状態・判定はサーバーが決める）。"""


def _validate_text(value: str, max_length: int, *, multiline: bool = False,
                   strip: bool = True) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n") if multiline else value
    if strip:
        text = text.strip()
    if not text.strip():
        raise ValueError("空白だけでは登録できません")
    if len(text) > max_length:
        raise ValueError(f"{max_length}文字以内で入力してください")
    allowed = {"\n", "\t"} if multiline else set()
    if any((unicodedata.category(c) == "Cc" and c not in allowed)
           or c in _BIDI_CONTROLS for c in text):
        raise ValueError("制御文字は使えません")
    return text


def _optional_text(value: str | None, max_length: int) -> str | None:
    """任意の理由欄。空白のみは未入力として扱う。"""
    if value is None or not value.strip():
        return None
    return _validate_text(value, max_length, multiline=True)


def _validate_decimal_text(value: str, max_value: Decimal | None = None) -> str:
    """十進文字列は半角の通常表記だけ。全角・指数・下線・空白入りは断る。"""
    if not _DECIMAL_RE.fullmatch(value):
        raise ValueError("数値の表記が不正です")
    if max_value is not None and Decimal(value) > max_value:
        raise ValueError("数値が上限を超えています")
    return value


def _strict_date(value):
    """日付はYYYY-MM-DDの文字列だけ。日時文字列や数値は断る。"""
    if type(value) is date:  # 内部呼び出し（デモ）用
        return value
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        raise ValueError("日付はYYYY-MM-DDで指定してください")
    return date.fromisoformat(value)


StrictDate = Annotated[date, BeforeValidator(_strict_date)]


def _safe_id(value: int) -> int:
    """経路のidが範囲外なら、存在しないidとして404に落とす。"""
    return value if 1 <= value <= MAX_ID else -1


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """持主認証はhttpOnlyクッキー。変更系はCSRFトークンも検査する。"""
    token = request.cookies.get(SESSION_COOKIE, "")
    uid = parse_token(token) if token else None
    user = db.get(User, uid) if uid else None
    if user is None:
        raise HTTPException(401, "ログインが必要です")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        csrf_cookie = request.cookies.get(CSRF_COOKIE, "")
        csrf_header = request.headers.get("x-csrf-token", "")
        if not csrf_cookie or not secrets.compare_digest(csrf_cookie, csrf_header):
            raise HTTPException(403, "CSRFトークンが不正です")
    return user


_rate: dict[int, list[float]] = defaultdict(list)


def current_agent(x_api_key: str = Header(default=""), db: Session = Depends(get_db)) -> Agent:
    key_id = x_api_key.split(".", 1)[0] if "." in x_api_key else ""
    agent = db.scalar(select(Agent).where(Agent.key_id == key_id)) if key_id else None
    if agent is None or agent.revoked_at is not None or not verify_api_key(x_api_key, agent.api_key_hash):
        raise HTTPException(401, "APIキーが不正です")
    now = time.time()
    hits = [t for t in _rate[agent.id] if now - t < 60]
    if len(hits) >= 60:
        raise HTTPException(429, "提出の回数制限を超えました")
    hits.append(now)
    _rate[agent.id] = hits
    return agent


def invoice_view(inv: Invoice, client_name: str = "", agent_name: str = "") -> dict:
    return {
        "id": inv.id, "proposal_group_id": inv.proposal_group_id,
        "client_id": inv.client_id, "client_name": client_name,
        "agent_id": inv.agent_id, "agent_name": agent_name,
        "version": inv.version, "status": inv.status,
        "payment_status": inv.payment_status,
        "overdue": bool(inv.status == "issued" and inv.payment_status != "paid"
                        and inv.due_date < date.today()),
        "lines": inv.lines_json, "claimed_total_yen": inv.claimed_total_yen,
        "subtotal_yen": inv.subtotal_yen, "tax_yen": inv.tax_yen,
        "total_yen": inv.total_yen, "verdict": inv.verdict,
        "reasons": (inv.verdict_reasons_json or {}).get("reasons", []),
        "caught_yen": inv.caught_yen, "revision_count": inv.revision_count,
        "period_start": str(inv.period_start), "period_end": str(inv.period_end),
        "due_date": str(inv.due_date),
        "issued_at": inv.issued_at.isoformat() if inv.issued_at else None,
        "payments": inv.payments_json, "paid_yen": inv.paid_yen,
        "diff_reason": inv.diff_reason, "replaces_id": inv.replaces_id,
        "created_at": inv.created_at.isoformat() if inv.created_at else None,
    }


def get_owned_invoice(db, user_id, invoice_id) -> Invoice:
    inv = db.scalar(select(Invoice).where(Invoice.id == _safe_id(invoice_id),
                                          Invoice.user_id == user_id))
    if inv is None:
        raise HTTPException(404, "請求が見つかりません")
    return inv


def latest_in_group(db, group_id) -> Invoice | None:
    return db.scalar(select(Invoice).where(Invoice.proposal_group_id == group_id)
                     .order_by(Invoice.version.desc()))


# ---------- ログイン ----------

class LoginIn(In):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def _email_must_be_sane(cls, value: str) -> str:
        return _validate_text(value, 255)

    @field_validator("password")
    @classmethod
    def _password_must_be_sane(cls, value: str) -> str:
        # 前後空白はパスワードの一部として扱い、取り除かない
        if not value or len(value) > 1024 or any(
                unicodedata.category(c) == "Cc" for c in value):
            raise ValueError("パスワードが不正です")
        return value


def _cookie_secure() -> bool:
    return os.environ.get("BANTO_COOKIE_SECURE", "") == "1"


_login_failures: dict[tuple[str, str], list[float]] = defaultdict(list)
_dummy_hash: str | None = None


@app.post("/api/login")
def login(body: LoginIn, request: Request, response: Response,
          db: Session = Depends(get_db)):
    global _dummy_hash
    # 同じ接続元・同じメールへの失敗が続いたら一時的に断る
    key = (request.client.host if request.client else "", body.email.lower())
    now = time.time()
    if len(_login_failures) > 10_000:  # 記録が際限なく溜まらないように
        _login_failures.clear()
    failures = [t for t in _login_failures[key] if now - t < 300]
    _login_failures[key] = failures
    if len(failures) >= 10:
        raise HTTPException(429, "ログイン試行が多すぎます。しばらく待ってください")
    user = db.scalar(select(User).where(User.email == body.email))
    if user is None:
        # 存在しないメールでも同じ検証を行い、応答時間で存在を漏らさない
        if _dummy_hash is None:
            _dummy_hash = hash_password(secrets.token_urlsafe(32))
        verify_password(body.password, _dummy_hash)
        failures.append(now)
        raise HTTPException(401, "メールアドレスまたはパスワードが違います")
    if not verify_password(body.password, user.password_hash):
        failures.append(now)
        raise HTTPException(401, "メールアドレスまたはパスワードが違います")
    _login_failures.pop(key, None)
    response.set_cookie(SESSION_COOKIE, make_token(user.id, ttl_seconds=SESSION_TTL),
                        max_age=SESSION_TTL, path="/", httponly=True,
                        samesite="lax", secure=_cookie_secure())
    response.set_cookie(CSRF_COOKIE, secrets.token_urlsafe(32),
                        max_age=SESSION_TTL, path="/", httponly=False,
                        samesite="lax", secure=_cookie_secure())
    return {"email": user.email, "approval_limit_yen": user.approval_limit_yen}


@app.post("/api/logout")
def logout(response: Response, user: User = Depends(current_user)):
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True,
                           samesite="lax", secure=_cookie_secure())
    response.delete_cookie(CSRF_COOKIE, path="/", httponly=False,
                           samesite="lax", secure=_cookie_secure())
    return {"logged_out": True}


@app.get("/api/me")
def me(user: User = Depends(current_user)):
    return {"email": user.email, "approval_limit_yen": user.approval_limit_yen}


class LimitIn(In):
    approval_limit_yen: StrictInt = Field(ge=0, le=100_000_000)


@app.post("/api/settings/approval-limit")
def set_limit(body: LimitIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    user.approval_limit_yen = body.approval_limit_yen
    audit(db, user.id, "human", user.id, "set_approval_limit", "user", user.id,
          {"approval_limit_yen": body.approval_limit_yen})
    db.commit()
    return {"approval_limit_yen": user.approval_limit_yen}


# ---------- 取引先・契約条件 ----------

class TermsItem(In):
    item_code: str
    unit_price_yen: MoneyInt
    quantity_limit: str | None = None
    tax_rate: StrictInt
    valid_from: str | None = None
    valid_to: str | None = None

    @field_validator("item_code")
    @classmethod
    def _item_code_must_be_sane(cls, value: str) -> str:
        return _validate_text(value, 64)

    @field_validator("tax_rate")
    @classmethod
    def _tax_rate_must_be_valid(cls, value: int) -> int:
        if value not in (0, 8, 10):
            raise ValueError("税率は0/8/10のいずれかです")
        return value

    @field_validator("quantity_limit")
    @classmethod
    def _quantity_limit_must_be_valid(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _validate_decimal_text(value)

    @field_validator("valid_from", "valid_to")
    @classmethod
    def _valid_period_must_be_date(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if not _DATE_RE.fullmatch(value):
            raise ValueError("有効期間はYYYY-MM-DDで指定してください")
        try:
            date.fromisoformat(value)
        except ValueError:
            raise ValueError("有効期間は日付で指定してください")
        return value

    @model_validator(mode="after")
    def _valid_period_must_not_be_reversed(self):
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            raise ValueError("有効期間が逆転しています")
        return self


class Terms(In):
    items: list[TermsItem] = Field(default=[], max_length=100)
    allow_discount: Annotated[bool, Field(strict=True)] = False
    # 値引きの定め: 税抜小計に対する率の上限(%)と、税抜値引き額の上限(円)
    discount_max_rate_percent: str | None = None
    discount_max_yen: Annotated[int | None, Field(strict=True, ge=0, lt=100_000_000)] = None

    @field_validator("discount_max_rate_percent")
    @classmethod
    def _discount_rate_must_be_valid(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _validate_decimal_text(value, max_value=Decimal(100))


class ClientIn(In):
    name: str
    terms: Terms | None = None

    @field_validator("name")
    @classmethod
    def _name_must_be_sane(cls, value: str) -> str:
        return _validate_text(value, 100)


def client_view(c: Client) -> dict:
    return {"id": c.id, "name": c.name, "terms_versions": c.terms_versions_json,
            "confirmed_terms_version": c.confirmed_terms_version}


@app.get("/api/clients")
def list_clients(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Client).where(Client.user_id == user.id)).all()
    return [client_view(c) for c in rows]


@app.post("/api/clients", status_code=201)
def create_client(body: ClientIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    versions = [body.terms.model_dump()] if body.terms else []
    c = Client(user_id=user.id, name=body.name, terms_versions_json=versions,
               confirmed_terms_version=None)
    db.add(c)
    db.flush()
    audit(db, user.id, "human", user.id, "create_client", "client", c.id)
    db.commit()
    return client_view(c)


@app.post("/api/clients/{client_id}/terms", status_code=201)
def add_terms(client_id: int, terms: Terms, user: User = Depends(current_user),
              db: Session = Depends(get_db)):
    """契約条件の候補を追加する。確定版は消さない。"""
    c = db.scalar(select(Client).where(Client.id == _safe_id(client_id), Client.user_id == user.id))
    if c is None:
        raise HTTPException(404, "取引先が見つかりません")
    versions = list(c.terms_versions_json or [])
    versions.append(terms.model_dump())
    c.terms_versions_json = versions
    audit(db, user.id, "human", user.id, "add_terms_candidate", "client", c.id,
          {"version": len(versions)})
    db.commit()
    return client_view(c)


class ConfirmTermsIn(In):
    version: StrictInt = Field(ge=1, le=1_000_000)  # 1始まり


@app.post("/api/clients/{client_id}/confirm-terms")
def confirm_terms(client_id: int, body: ConfirmTermsIn, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    c = db.scalar(select(Client).where(Client.id == _safe_id(client_id), Client.user_id == user.id))
    if c is None:
        raise HTTPException(404, "取引先が見つかりません")
    if not (1 <= body.version <= len(c.terms_versions_json or [])):
        raise HTTPException(422, "その版の契約条件はありません")
    c.confirmed_terms_version = body.version
    audit(db, user.id, "human", user.id, "confirm_terms", "client", c.id,
          {"version": body.version})
    db.commit()
    return client_view(c)


def confirmed_terms(c: Client) -> dict:
    if not c.confirmed_terms_version:
        return {"items": [], "allow_discount": False,
                "discount_max_rate_percent": None, "discount_max_yen": None}
    return c.terms_versions_json[c.confirmed_terms_version - 1]


@app.post("/api/agent/clients/{client_id}/terms", status_code=201)
def agent_add_terms_candidate(client_id: int, terms: Terms,
                              agent: Agent = Depends(current_agent),
                              db: Session = Depends(get_db)):
    """AIが契約条件の候補を提出する。確定版は上書きせず、確定の経路はない。"""
    c = db.scalar(select(Client).where(Client.id == _safe_id(client_id),
                                       Client.user_id == agent.user_id))
    if c is None:
        raise HTTPException(404, "取引先が見つかりません")
    versions = list(c.terms_versions_json or [])
    versions.append(terms.model_dump())
    c.terms_versions_json = versions
    audit(db, agent.user_id, "ai", agent.id, "submit_terms_candidate",
          "client", c.id, {"version": len(versions)})
    db.commit()
    view = client_view(c)
    view["candidate_version"] = len(versions)
    return view


# ---------- エージェント登録 ----------

class AgentIn(In):
    name: str

    @field_validator("name")
    @classmethod
    def _name_must_be_sane(cls, value: str) -> str:
        return _validate_text(value, 100)


@app.get("/api/agents")
def list_agents(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Agent).where(Agent.user_id == user.id)).all()
    return [{"id": a.id, "name": a.name, "key_id": a.key_id, "is_demo": a.is_demo,
             "revoked": a.revoked_at is not None} for a in rows]


@app.post("/api/agents", status_code=201)
def create_agent(body: AgentIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    key_id, plain, hashed = make_api_key()
    a = Agent(user_id=user.id, name=body.name, key_id=key_id, api_key_hash=hashed)
    db.add(a)
    db.flush()
    audit(db, user.id, "human", user.id, "create_agent", "agent", a.id)
    db.commit()
    # 平文キーは発行直後の一度だけ返す
    return {"id": a.id, "name": a.name, "api_key": plain}


@app.post("/api/agents/{agent_id}/revoke")
def revoke_agent(agent_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = db.scalar(select(Agent).where(Agent.id == _safe_id(agent_id), Agent.user_id == user.id))
    if a is None:
        raise HTTPException(404, "エージェントが見つかりません")
    a.revoked_at = utcnow()
    audit(db, user.id, "human", user.id, "revoke_agent", "agent", a.id)
    db.commit()
    return {"id": a.id, "revoked": True}


# ---------- 請求案の提出（エージェント／デモ共通の内部処理） ----------

class LineIn(In):
    item_code: str
    quantity: str  # 文字列で受け、Decimalで計算する
    unit_price_yen: MoneyInt
    tax_rate: StrictInt

    @field_validator("item_code")
    @classmethod
    def _item_code_must_be_sane(cls, value: str) -> str:
        # 空の品目コードは契約にない品目として要確認にする既存仕様を保つ
        if len(value) > 64 or any(
                unicodedata.category(c) == "Cc" or c in _BIDI_CONTROLS
                for c in value):
            raise ValueError("品目コードが不正です")
        return value

    @field_validator("quantity")
    @classmethod
    def _quantity_must_be_sane(cls, value: str) -> str:
        # 半角・小数第2位まで・正の数・1億以下。全角や指数表記は断る
        if not _QUANTITY_RE.fullmatch(value):
            raise ValueError("数量は正の数で、小数第2位までです")
        qty = Decimal(value)
        if qty <= 0 or qty > 100_000_000:
            raise ValueError("数量は正の数で、1億以下です")
        return value


class SubmitIn(In):
    client_id: IdInt
    lines: list[LineIn] = Field(min_length=1, max_length=50)
    claimed_total_yen: MoneyInt
    period_start: StrictDate
    period_end: StrictDate
    due_date: StrictDate
    idempotency_key: str
    proposal_group_id: str | None = None  # 修正の場合に指定
    replaces_id: Annotated[int | None, Field(strict=True, ge=1, le=MAX_ID)] = None

    @field_validator("idempotency_key")
    @classmethod
    def _key_must_be_sane(cls, value: str) -> str:
        # キーはそのまま照合するので前後空白は取り除かない
        return _validate_text(value, 128, strip=False)

    @field_validator("proposal_group_id")
    @classmethod
    def _group_must_be_sane(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _validate_text(value, 64, strip=False)


def submit_invoice(db: Session, agent: Agent, body: SubmitIn) -> tuple[Invoice, bool]:
    """提出と検品。戻り値は (請求行, 既存結果の再送かどうか)。"""
    payload = body.model_dump(mode="json")
    body_hash = canonical_body_hash(payload)

    existing = db.scalar(select(Invoice).where(
        Invoice.agent_id == agent.id, Invoice.idempotency_key == body.idempotency_key))
    if existing is not None:
        if existing.body_hash != body_hash:
            raise HTTPException(409, "同じ冪等キーで本文が違います")
        return existing, True

    client = db.scalar(select(Client).where(Client.id == body.client_id,
                                            Client.user_id == agent.user_id))
    if client is None:
        raise HTTPException(404, "取引先が見つかりません")
    if body.period_end < body.period_start:
        raise HTTPException(422, "対象期間が逆転しています")
    if abs(body.claimed_total_yen) >= 100_000_000:
        raise HTTPException(422, "金額が上限を超えています")
    for line in body.lines:
        try:
            qty = Decimal(line.quantity)
        except InvalidOperation:
            raise HTTPException(422, "数量が不正です")
        if not qty.is_finite() or qty <= 0 or -qty.as_tuple().exponent > 2:
            raise HTTPException(422, "数量は正の数で、小数第2位までです")
        if abs(line.unit_price_yen) >= 100_000_000:
            raise HTTPException(422, "単価が上限を超えています")

    # 版と修正回数はサーバーが決める
    if body.proposal_group_id:
        prev = latest_in_group(db, body.proposal_group_id)
        if prev is None or prev.user_id != agent.user_id or prev.agent_id != agent.id:
            raise HTTPException(404, "修正対象の請求案が見つかりません")
        if prev.status == "hold":
            raise HTTPException(409, "保留中は修正案を提出できません。持主の保留解除を待ってください")
        if prev.status != "returned":
            raise HTTPException(409, "この請求案は修正を受け付けていません")
        group_id = body.proposal_group_id
        version = prev.version + 1
        revision_count = prev.revision_count + 1
    else:
        group_id = uuid.uuid4().hex
        version = 1
        revision_count = 0

    # 同期間の重なりと累計数量（同じ束の旧版は除く）
    others = db.scalars(select(Invoice).where(
        Invoice.user_id == agent.user_id, Invoice.client_id == body.client_id,
        Invoice.proposal_group_id != group_id,
        Invoice.status.in_(("pending", "issued", "hold")),
        Invoice.period_start <= body.period_end,
        Invoice.period_end >= body.period_start)).all()
    # 束ごとに最新版だけを見る
    latest_by_group: dict[str, Invoice] = {}
    for o in others:
        if o.proposal_group_id not in latest_by_group or o.version > latest_by_group[o.proposal_group_id].version:
            latest_by_group[o.proposal_group_id] = o
    existing_qty: dict[str, Decimal] = {}
    has_overlap = False
    submitted_codes = {l.item_code for l in body.lines}
    for o in latest_by_group.values():
        for l in o.lines_json:
            if l["item_code"] in submitted_codes:
                has_overlap = True
                existing_qty[l["item_code"]] = existing_qty.get(l["item_code"], Decimal(0)) + Decimal(str(l["quantity"]))

    terms = confirmed_terms(client)
    result = check_invoice([l.model_dump() for l in body.lines], body.claimed_total_yen,
                           terms, body.period_start, body.period_end,
                           existing_quantities=existing_qty, has_overlap=has_overlap)
    # 金額は1億円未満とし、超えた提出は受け付けない（巨大数量での溢れ防止も兼ねる）
    if max(abs(result["total_yen"]), abs(result["subtotal_yen"]),
           abs(result["caught_yen"])) >= 100_000_000:
        raise HTTPException(422, "金額が上限を超えています")

    # 捕まえた金額は束の中で最初のFAILにだけ記録する
    already_caught = db.scalar(select(func.coalesce(func.sum(Invoice.caught_yen), 0)).where(
        Invoice.proposal_group_id == group_id)) or 0
    caught = result["caught_yen"] if already_caught == 0 else 0

    # 保留解除は次の修正1回だけを許す。解除なしで上限を超えたら再び保留。
    released = body.proposal_group_id and db.scalar(select(AuditLog).where(
        AuditLog.action == "release_hold", AuditLog.target_type == "invoice",
        AuditLog.target_id == prev.id)) is not None
    if revision_count > 3 and not released:
        status = "hold"
    elif result["verdict"] == "FAIL":
        status = "returned"  # FAILは自動差し戻し
    else:
        status = "pending"

    inv = Invoice(
        proposal_group_id=group_id, user_id=agent.user_id, client_id=body.client_id,
        agent_id=agent.id, version=version, status=status, payment_status="unpaid",
        lines_json=[l.model_dump() for l in body.lines],
        claimed_total_yen=body.claimed_total_yen,
        subtotal_yen=result["subtotal_yen"], tax_yen=result["tax_yen"],
        total_yen=result["total_yen"], verdict=result["verdict"],
        verdict_reasons_json={"reasons": result["reasons"], "terms": terms},
        caught_yen=caught, idempotency_key=body.idempotency_key, body_hash=body_hash,
        revision_count=revision_count, period_start=body.period_start,
        period_end=body.period_end, due_date=body.due_date,
        payments_json=[], paid_yen=0, replaces_id=body.replaces_id)
    db.add(inv)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        again = db.scalar(select(Invoice).where(
            Invoice.agent_id == agent.id, Invoice.idempotency_key == body.idempotency_key))
        if again is not None and again.body_hash == body_hash:
            return again, True
        raise HTTPException(409, "同じ冪等キーで本文が違います")
    audit(db, agent.user_id, "ai", agent.id, "submit_invoice", "invoice", inv.id,
          {"version": version, "revision_count": revision_count})
    audit(db, agent.user_id, "program", None, "check_invoice", "invoice", inv.id,
          {"verdict": result["verdict"], "caught_yen": caught})
    db.commit()
    return inv, False


@app.post("/api/agent/invoices", status_code=201)
def agent_submit(body: SubmitIn, agent: Agent = Depends(current_agent),
                 db: Session = Depends(get_db)):
    inv, replayed = submit_invoice(db, agent, body)
    view = invoice_view(inv)
    view["replayed"] = replayed
    return view


@app.get("/api/agent/invoices/{group_id}")
def agent_result(group_id: str, agent: Agent = Depends(current_agent),
                 db: Session = Depends(get_db)):
    inv = latest_in_group(db, group_id)
    if inv is None or inv.agent_id != agent.id:
        raise HTTPException(404, "請求案が見つかりません")
    return invoice_view(inv)


def _shifted_date(base: date, offset: int) -> date | None:
    """期日が日付の上限・下限に近い場合でも例外にしない。"""
    try:
        return base + timedelta(days=offset)
    except OverflowError:
        return None


@app.get("/api/agent/tasks")
def agent_tasks(agent: Agent = Depends(current_agent), db: Session = Depends(get_db)):
    today = date.today()
    rows = db.scalars(select(Invoice).where(
        Invoice.user_id == agent.user_id, Invoice.status == "issued",
        Invoice.payment_status != "paid")).all()
    tasks = []
    for inv in rows:
        for offset in (-3, 3, 10):
            when = _shifted_date(inv.due_date, offset)
            if when is not None and when <= today:
                exists = db.scalar(select(Reminder).where(
                    Reminder.invoice_id == inv.id, Reminder.scheduled_for == when))
                if exists is None:
                    tasks.append({"type": "reminder", "invoice_id": inv.id,
                                  "scheduled_for": str(when), "due_date": str(inv.due_date)})
    return tasks


class ReminderIn(In):
    invoice_id: IdInt
    body: str
    scheduled_for: StrictDate

    @field_validator("body")
    @classmethod
    def _body_must_be_sane(cls, value: str) -> str:
        return _validate_text(value, 2000, multiline=True)


@app.post("/api/agent/reminders", status_code=201)
def agent_reminder(body: ReminderIn, agent: Agent = Depends(current_agent),
                   db: Session = Depends(get_db)):
    inv = db.scalar(select(Invoice).where(Invoice.id == body.invoice_id,
                                          Invoice.user_id == agent.user_id))
    if inv is None:
        raise HTTPException(404, "請求が見つかりません")
    if inv.status != "issued":
        raise HTTPException(422, "発行済みの請求にだけ催促できます")
    if inv.payment_status == "paid":
        raise HTTPException(422, "入金済みの請求には催促できません")
    allowed = {d for o in (-3, 3, 10) if (d := _shifted_date(inv.due_date, o)) is not None}
    if body.scheduled_for not in allowed:
        raise HTTPException(422, "催促は期日の3日前、超過後3日、10日にだけ作れます")
    count = db.scalar(select(func.count(Reminder.id)).where(Reminder.invoice_id == inv.id))
    if count >= 3:
        raise HTTPException(429, "催促は最大3回までです")
    dup = db.scalar(select(Reminder).where(Reminder.invoice_id == inv.id,
                                           Reminder.scheduled_for == body.scheduled_for))
    if dup is not None:
        raise HTTPException(409, "その日の催促は既にあります")
    r = Reminder(user_id=agent.user_id, invoice_id=inv.id, agent_id=agent.id,
                 body=body.body, status="pending", scheduled_for=body.scheduled_for)
    db.add(r)
    try:
        db.flush()
    except IntegrityError:
        # 同じ日の催促を同時に作った場合。一意制約で止めて409にする
        db.rollback()
        raise HTTPException(409, "その日の催促は既にあります")
    audit(db, agent.user_id, "ai", agent.id, "submit_reminder", "reminder", r.id)
    db.commit()
    return {"id": r.id, "invoice_id": inv.id, "status": r.status,
            "scheduled_for": str(r.scheduled_for), "body": r.body}


# ---------- 承認箱・判子 ----------

@app.get("/api/inbox")
def inbox(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Invoice).where(
        Invoice.user_id == user.id, Invoice.status.in_(("pending", "hold")))).all()
    latest = {}
    for inv in rows:
        if inv.proposal_group_id not in latest or inv.version > latest[inv.proposal_group_id].version:
            latest[inv.proposal_group_id] = inv
    clients = {c.id: c.name for c in db.scalars(select(Client).where(Client.user_id == user.id))}
    agents = {a.id: a.name for a in db.scalars(select(Agent).where(Agent.user_id == user.id))}
    fail_count = db.scalar(select(func.count(Invoice.id)).where(
        Invoice.user_id == user.id, Invoice.status == "returned",
        Invoice.verdict == "FAIL")) or 0
    caught = db.scalar(select(func.coalesce(func.sum(Invoice.caught_yen), 0)).where(
        Invoice.user_id == user.id)) or 0
    # 連続確認: 直近の差し戻し以降の承認回数
    actions = db.scalars(select(AuditLog).where(
        AuditLog.user_id == user.id,
        AuditLog.action.in_(("approve_invoice", "return_invoice")))
        .order_by(AuditLog.id.desc())).all()
    streak = 0
    for a in actions:
        if a.action == "approve_invoice":
            streak += 1
        else:
            break
    reminders = db.scalars(select(Reminder).where(
        Reminder.user_id == user.id, Reminder.status.in_(("pending", "approved")))).all()
    return {
        "invoices": [invoice_view(i, clients.get(i.client_id, ""), agents.get(i.agent_id, ""))
                     for i in sorted(latest.values(), key=lambda x: x.id)],
        "reminders": [{"id": r.id, "invoice_id": r.invoice_id, "body": r.body,
                       "status": r.status, "scheduled_for": str(r.scheduled_for)}
                      for r in reminders],
        "fail_count": fail_count, "caught_yen": int(caught), "streak": streak,
        "approval_limit_yen": user.approval_limit_yen,
    }


class ApproveIn(In):
    amount_input: Annotated[int | None, Field(
        strict=True, gt=-100_000_000, lt=100_000_000)] = None
    reason: str | None = None

    @field_validator("reason")
    @classmethod
    def _reason_must_be_sane(cls, value: str | None) -> str | None:
        return _optional_text(value, 500)


@app.post("/api/invoices/{invoice_id}/approve")
def approve(invoice_id: int, body: ApproveIn, user: User = Depends(current_user),
            db: Session = Depends(get_db)):
    inv = get_owned_invoice(db, user.id, invoice_id)
    latest = latest_in_group(db, inv.proposal_group_id)
    if latest is None or latest.id != inv.id:
        raise HTTPException(409, "古い版には判子を押せません")
    if inv.verdict == "FAIL" or inv.status != "pending":
        raise HTTPException(422, "この請求案は承認できません")
    if inv.verdict == "要確認" and not (body.reason and body.reason.strip()):
        raise HTTPException(422, "要確認の承認には理由が必要です")
    if inv.total_yen > user.approval_limit_yen and body.amount_input != inv.total_yen:
        raise HTTPException(422, "承認上限を超えるため、金額の再確認が必要です")
    # 条件付き更新で同時押し・二重押しを止める
    result = db.execute(update(Invoice).where(
        Invoice.id == inv.id, Invoice.user_id == user.id,
        Invoice.status == "pending", Invoice.version == inv.version)
        .values(status="issued", issued_at=utcnow(), updated_at=utcnow()))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "既に処理されています")
    audit(db, user.id, "human", user.id, "approve_invoice", "invoice", inv.id,
          {"total_yen": inv.total_yen, "reason": body.reason})
    db.commit()
    db.refresh(inv)
    return invoice_view(inv)


class ReasonIn(In):
    reason: str

    @field_validator("reason")
    @classmethod
    def _reason_must_be_sane(cls, value: str) -> str:
        return _validate_text(value, 500, multiline=True)


@app.post("/api/invoices/{invoice_id}/return")
def return_invoice(invoice_id: int, body: ReasonIn, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    inv = get_owned_invoice(db, user.id, invoice_id)
    if inv.status not in ("pending", "hold"):
        raise HTTPException(422, "この請求案は差し戻せません")
    result = db.execute(update(Invoice).where(
        Invoice.id == inv.id, Invoice.user_id == user.id,
        Invoice.status.in_(("pending", "hold")))
        .values(status="returned", updated_at=utcnow()))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "既に処理されています")
    inv.status = "returned"
    audit(db, user.id, "human", user.id, "return_invoice", "invoice", inv.id,
          {"reason": body.reason})
    db.commit()
    return invoice_view(inv)


@app.post("/api/invoices/{invoice_id}/release-hold")
def release_hold(invoice_id: int, body: ReasonIn, user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    inv = get_owned_invoice(db, user.id, invoice_id)
    if inv.status != "hold":
        raise HTTPException(422, "保留中の請求案ではありません")
    to_status = "returned" if inv.verdict == "FAIL" else "pending"
    result = db.execute(update(Invoice).where(
        Invoice.id == inv.id, Invoice.user_id == user.id,
        Invoice.status == "hold")
        .values(status=to_status, updated_at=utcnow()))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "既に処理されています")
    inv.status = to_status
    audit(db, user.id, "human", user.id, "release_hold", "invoice", inv.id,
          {"reason": body.reason, "to": inv.status})
    db.commit()
    return invoice_view(inv)


@app.post("/api/invoices/{invoice_id}/void")
def void_invoice(invoice_id: int, body: ReasonIn, user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    inv = get_owned_invoice(db, user.id, invoice_id)
    if inv.status != "issued" or inv.payment_status != "unpaid" or inv.paid_yen != 0:
        raise HTTPException(422, "取消は未入金の発行済み請求だけです")
    result = db.execute(update(Invoice).where(
        Invoice.id == inv.id, Invoice.user_id == user.id,
        Invoice.status == "issued", Invoice.payment_status == "unpaid",
        Invoice.paid_yen == 0)
        .values(status="voided", updated_at=utcnow()))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "既に処理されています")
    inv.status = "voided"
    audit(db, user.id, "human", user.id, "void_invoice", "invoice", inv.id,
          {"reason": body.reason})
    db.commit()
    return invoice_view(inv)


class PaymentIn(In):
    amount_yen: StrictInt = Field(gt=0, lt=100_000_000)
    paid_date: StrictDate
    diff_reason: str | None = None

    @field_validator("diff_reason")
    @classmethod
    def _diff_reason_must_be_sane(cls, value: str | None) -> str | None:
        return _optional_text(value, 500)


@app.post("/api/invoices/{invoice_id}/payment")
def record_payment(invoice_id: int, body: PaymentIn, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    inv = get_owned_invoice(db, user.id, invoice_id)
    if inv.status != "issued":
        raise HTTPException(422, "発行済みの請求にだけ入金を記録できます")
    if inv.payment_status == "paid":
        raise HTTPException(422, "入金済みの請求には追加入金できません")
    payments = list(inv.payments_json or [])
    payments.append({"amount_yen": body.amount_yen, "paid_date": str(body.paid_date)})
    paid_yen = sum(p["amount_yen"] for p in payments)
    if paid_yen == inv.total_yen:
        payment_status = "paid"
    elif body.diff_reason:
        # 差額の理由を人が確定した場合だけ完了にする
        payment_status = "paid"
    elif paid_yen < inv.total_yen:
        payment_status = "partial"
    else:
        payment_status = "diff_review"
    values = {"payments_json": payments, "paid_yen": paid_yen,
              "payment_status": payment_status, "updated_at": utcnow()}
    if body.diff_reason and payment_status == "paid":
        values["diff_reason"] = body.diff_reason
    # 読んだ時点の入金状態・合計と一致するときだけ書く。同時入金で上書きしない
    result = db.execute(update(Invoice).where(
        Invoice.id == inv.id, Invoice.user_id == user.id,
        Invoice.status == "issued",
        Invoice.payment_status == inv.payment_status,
        Invoice.paid_yen == inv.paid_yen).values(**values))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "既に処理されています")
    inv.payments_json = payments
    inv.paid_yen = paid_yen
    inv.payment_status = payment_status
    if "diff_reason" in values:
        inv.diff_reason = values["diff_reason"]
    audit(db, user.id, "human", user.id, "record_payment", "invoice", inv.id,
          {"amount_yen": body.amount_yen, "paid_yen": inv.paid_yen,
           "payment_status": inv.payment_status})
    db.commit()
    return invoice_view(inv)


# ---------- 催促の承認 ----------

def get_owned_reminder(db, user_id, reminder_id) -> Reminder:
    r = db.scalar(select(Reminder).where(Reminder.id == _safe_id(reminder_id),
                                         Reminder.user_id == user_id))
    if r is None:
        raise HTTPException(404, "催促が見つかりません")
    return r


@app.post("/api/reminders/{reminder_id}/approve")
def approve_reminder(reminder_id: int, user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    r = get_owned_reminder(db, user.id, reminder_id)
    if r.status != "pending":
        raise HTTPException(422, "この催促案は承認できません")
    result = db.execute(update(Reminder).where(
        Reminder.id == r.id, Reminder.user_id == user.id,
        Reminder.status == "pending")
        .values(status="approved", updated_at=utcnow()))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "既に処理されています")
    r.status = "approved"
    audit(db, user.id, "human", user.id, "approve_reminder", "reminder", r.id)
    db.commit()
    return {"id": r.id, "status": r.status}


@app.post("/api/reminders/{reminder_id}/return")
def return_reminder(reminder_id: int, body: ReasonIn, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    r = get_owned_reminder(db, user.id, reminder_id)
    if r.status not in ("pending", "approved"):
        raise HTTPException(422, "この催促案は差し戻せません")
    result = db.execute(update(Reminder).where(
        Reminder.id == r.id, Reminder.user_id == user.id,
        Reminder.status.in_(("pending", "approved")))
        .values(status="returned", updated_at=utcnow()))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "既に処理されています")
    r.status = "returned"
    audit(db, user.id, "human", user.id, "return_reminder", "reminder", r.id,
          {"reason": body.reason})
    db.commit()
    return {"id": r.id, "status": r.status}


@app.post("/api/reminders/{reminder_id}/sent")
def sent_reminder(reminder_id: int, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    r = get_owned_reminder(db, user.id, reminder_id)
    if r.status != "approved":
        raise HTTPException(422, "承認済みの催促だけ送信済みにできます")
    sent_at = utcnow()
    result = db.execute(update(Reminder).where(
        Reminder.id == r.id, Reminder.user_id == user.id,
        Reminder.status == "approved")
        .values(status="sent", sent_at=sent_at, updated_at=utcnow()))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "既に処理されています")
    r.status = "sent"
    r.sent_at = sent_at
    audit(db, user.id, "human", user.id, "sent_reminder", "reminder", r.id)
    db.commit()
    return {"id": r.id, "status": r.status}


# ---------- 帳簿・監査ログ ----------

@app.get("/api/ledger")
def ledger(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Invoice).where(
        Invoice.user_id == user.id, Invoice.status.in_(("issued", "voided")))
        .order_by(Invoice.id.desc())).all()
    clients = {c.id: c.name for c in db.scalars(select(Client).where(Client.user_id == user.id))}
    monthly: dict[str, dict] = {}
    for inv in rows:
        if inv.status == "issued" and inv.issued_at:
            key = inv.issued_at.strftime("%Y-%m")
            monthly.setdefault(key, {"month": key, "issued_yen": 0, "paid_yen": 0})
            monthly[key]["issued_yen"] += inv.total_yen
        for p in inv.payments_json or []:
            key = str(p["paid_date"])[:7]
            monthly.setdefault(key, {"month": key, "issued_yen": 0, "paid_yen": 0})
            monthly[key]["paid_yen"] += p["amount_yen"]
    caught = db.scalar(select(func.coalesce(func.sum(Invoice.caught_yen), 0)).where(
        Invoice.user_id == user.id)) or 0
    return {"invoices": [invoice_view(i, clients.get(i.client_id, "")) for i in rows],
            "monthly": [monthly[k] for k in sorted(monthly)],
            "caught_yen": int(caught)}


@app.get("/api/audit-logs")
def audit_logs(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditLog).where(AuditLog.user_id == user.id)
                      .order_by(AuditLog.id.desc()).limit(200)).all()
    return [{"id": a.id, "actor_type": a.actor_type, "actor_id": a.actor_id,
             "action": a.action, "target_type": a.target_type,
             "target_id": a.target_id, "detail": a.detail_json,
             "created_at": a.created_at.isoformat() if a.created_at else None}
            for a in rows]


# ---------- デモ ----------

DEMO_TERMS = {"items": [{"item_code": "WORK", "unit_price_yen": 5000,
                         "quantity_limit": "100", "tax_rate": 10,
                         "valid_from": None, "valid_to": None}],
              "allow_discount": False, "discount_max_rate_percent": None,
              "discount_max_yen": None}


def ensure_demo_agent(db: Session, user: User) -> Agent:
    agent = db.scalar(select(Agent).where(Agent.user_id == user.id, Agent.is_demo.is_(True)))
    if agent is None:
        key_id, _plain, hashed = make_api_key()  # 平文は捨てる。キーは使わない
        agent = Agent(user_id=user.id, name="デモエージェント（台本）",
                      key_id=key_id, api_key_hash=hashed, is_demo=True)
        db.add(agent)
        db.flush()
    return agent


@app.post("/api/demo/run")
def demo_run(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """台本どおり、単価5,500円でFAIL、修正して5,000円でPASSを提出する。

    デモはAIではない。内部の提出処理をそのまま通す。
    """
    agent = ensure_demo_agent(db, user)
    # デモ取引先は再利用し、設定画面に溜めない
    client = None
    for name in ("デモ取引先", "デモ取引先（初期）"):
        for cand in db.scalars(select(Client).where(
                Client.user_id == user.id, Client.name == name)).all():
            if confirmed_terms(cand) == DEMO_TERMS:
                client = cand
                break
        if client is not None:
            break
    if client is None:
        client = Client(user_id=user.id, name="デモ取引先",
                        terms_versions_json=[DEMO_TERMS], confirmed_terms_version=1)
        db.add(client)
        db.flush()
    today = date.today()
    # 既存のデモ請求と期間が重ならないよう、30日窓を過去へずらす
    busy = db.scalars(select(Invoice).where(
        Invoice.user_id == user.id, Invoice.client_id == client.id,
        Invoice.status.in_(("pending", "issued", "hold")))).all()
    period_end = today
    for _ in range(240):
        period_start = period_end - timedelta(days=29)
        if not any(i.period_start <= period_end and i.period_end >= period_start
                   for i in busy):
            break
        period_end -= timedelta(days=30)
    else:
        period_start = period_end - timedelta(days=29)
    due = today + timedelta(days=30)
    run_id = uuid.uuid4().hex[:8]

    def body(unit_price, key, group=None):
        subtotal = unit_price * 10
        total = subtotal + subtotal // 10
        return SubmitIn(
            client_id=client.id,
            lines=[LineIn(item_code="WORK", quantity="10",
                          unit_price_yen=unit_price, tax_rate=10)],
            claimed_total_yen=total, period_start=period_start,
            period_end=period_end, due_date=due,
            idempotency_key=f"demo-{run_id}-{key}", proposal_group_id=group)

    first, _ = submit_invoice(db, agent, body(5500, "fail"))
    second, _ = submit_invoice(db, agent, body(5000, "pass", first.proposal_group_id))
    audit(db, user.id, "program", None, "demo_run", "invoice", second.id,
          {"note": "デモはAIではありません"})
    db.commit()
    return {"note": "デモはAIではありません。決められた手順で提出する台本です。",
            "first": invoice_view(first, client.name, agent.name),
            "second": invoice_view(second, client.name, agent.name)}


@app.get("/api/health")
def health():
    return {"status": "ok"}
