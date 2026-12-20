import hashlib
import os
import re
import secrets
from functools import wraps

from cryptography.fernet import Fernet, InvalidToken
from flask import abort, current_app, flash, redirect, request, session, url_for
from flask_login import current_user, logout_user


# Паттерны для выявления и блокировки попыток XSS-атак
XSS_PATTERNS = [
    re.compile(r"<\s*script", re.IGNORECASE),
    re.compile(r"javascript\s*:", re.IGNORECASE),
    re.compile(r"on(error|load|click|mouseover|focus)\s*=", re.IGNORECASE),
    re.compile(r"<\s*iframe", re.IGNORECASE),
    re.compile(r"<\s*svg[^>]*onload", re.IGNORECASE),
]


def get_fernet() -> Fernet:
    """Возвращает объект Fernet с ключом из конфигурации."""
    key = current_app.config.get("FERNET_KEY") or os.getenv("FERNET_KEY")
    if not key or "replace-with" in key:
        # Детерминированный fallback-ключ только для dev/test при отсутствии .env
        raw = hashlib.sha256(current_app.config["SECRET_KEY"].encode("utf-8")).digest()
        import base64
        key = base64.urlsafe_b64encode(raw).decode("utf-8")
    return Fernet(key.encode("utf-8") if isinstance(key, str) else key)


def encrypt_value(plaintext: str | None) -> str | None:
    if not plaintext:
        return None
    f = get_fernet()
    return f.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_value(ciphertext: str | None) -> str | None:
    if not ciphertext:
        return None
    f = get_fernet()
    try:
        return f.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return "[Ошибка расшифровки]"


def contains_xss(text: str | None) -> bool:
    if not text:
        return False
    return any(pattern.search(text) for pattern in XSS_PATTERNS)


def log_security_event(event_type: str, details: str, severity: str = "INFO", user_id: int | None = None):
    """Записывает событие безопасности в таблицу audit_logs."""
    from app import db
    from app.models import AuditLog

    uid = user_id
    if uid is None and current_user and getattr(current_user, "is_authenticated", False):
        uid = current_user.id

    ip_addr = request.remote_addr if request else "127.0.0.1"
    ua = (request.headers.get("User-Agent", "")[:250]) if request else "system"

    entry = AuditLog(
        user_id=uid,
        event_type=event_type,
        ip_address=ip_addr,
        user_agent=ua,
        details=details[:500],
        severity=severity,
    )
    db.session.add(entry)
    db.session.commit()


def create_user_session(user_id: int) -> str:
    """Создает запись активной сессии в БД для контроля и возможности отзыва."""
    from datetime import datetime, timedelta, timezone
    from app import db
    from app.models import UserSession

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    sess = UserSession(
        user_id=user_id,
        session_token_hash=token_hash,
        ip_address=request.remote_addr or "127.0.0.1",
        user_agent=(request.headers.get("User-Agent", "")[:250]),
        created_at=now,
        expires_at=now + timedelta(hours=4),
        is_revoked=False,
    )
    db.session.add(sess)
    db.session.commit()
    session["sid"] = raw_token
    session.permanent = True
    return raw_token


def verify_active_session():
    """Проверяет, не была ли текущая сессия отозвана администратором или пользователем."""
    if not current_user.is_authenticated:
        return
    raw_token = session.get("sid")
    from app.models import UserSession, utcnow_naive
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest() if raw_token else None
    sess = UserSession.query.filter_by(session_token_hash=token_hash, user_id=current_user.id).first() if token_hash else None
    if not current_user.is_active or not sess or sess.is_revoked or sess.expires_at <= utcnow_naive():
        logout_user()
        session.clear()
        flash("Ваша сессия недействительна или истекла. Войдите повторно.", "warning")


def role_required(*roles):
    """Декоратор ролевого разграничения доступа (RBAC) с логированием нарушений."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not current_user.is_authenticated:
                return redirect(url_for("auth.login"))
            if current_user.role not in roles:
                log_security_event(
                    event_type="UNAUTHORIZED_ACCESS_ATTEMPT",
                    details=f"Попытка доступа к {request.path} с ролью '{current_user.role}'. Требуется: {roles}",
                    severity="WARNING",
                    user_id=current_user.id,
                )
                abort(403)
            return fn(*args, **kwargs)
        return wrapper
    return decorator
