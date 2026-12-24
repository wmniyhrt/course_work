import base64
import hashlib
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps

from cryptography.fernet import Fernet, InvalidToken
from flask import abort, current_app, flash, redirect, request, session, url_for
from flask_login import current_user, logout_user


# Паттерны для выявления и блокировки попыток XSS-атак
XSS_PATTERNS = [
    re.compile(r"<\s*script", re.IGNORECASE),
    re.compile(r"javascript\s*:", re.IGNORECASE),
    re.compile(r"on(error|load|click|mouseover|focus|submit|input)\s*=", re.IGNORECASE),
    re.compile(r"<\s*iframe", re.IGNORECASE),
    re.compile(r"<\s*svg[^>]*onload", re.IGNORECASE),
    re.compile(r"<\s*object", re.IGNORECASE),
    re.compile(r"<\s*embed", re.IGNORECASE),
]

MAX_FAILED_LOGINS = 5
LOCKOUT_WINDOW_MINUTES = 10


def get_fernet() -> Fernet:
    """Возвращает объект Fernet с ключом из конфигурации."""
    key = current_app.config.get("FERNET_KEY") or os.getenv("FERNET_KEY")
    if not key or "replace-with" in key:
        raw = hashlib.sha256(current_app.config["SECRET_KEY"].encode("utf-8")).digest()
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

    ip_addr = (request.remote_addr or "127.0.0.1") if request else "127.0.0.1"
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


def create_notification(user_id: int, title: str, message: str, category: str = "info"):
    """Создаёт уведомление для пользователя в личном кабинете."""
    from app import db
    from app.models import Notification

    note = Notification(
        user_id=user_id,
        title=title[:120],
        message=message[:400],
        category=category,
        is_read=False,
    )
    db.session.add(note)
    db.session.commit()


def check_login_rate_limit(username: str, ip_address: str) -> tuple[bool, int]:
    """Проверяет лимит неудачных попыток входа (защита от brute-force).
    Возвращает (is_blocked, failed_count)."""
    from app.models import LoginAttempt, utcnow_naive

    window_start = utcnow_naive() - timedelta(minutes=LOCKOUT_WINDOW_MINUTES)
    failed_count = (
        LoginAttempt.query.filter(
            LoginAttempt.success.is_(False),
            LoginAttempt.attempted_at >= window_start,
            ((LoginAttempt.username == username.strip().lower()) | (LoginAttempt.ip_address == ip_address)),
        ).count()
    )
    return failed_count >= MAX_FAILED_LOGINS, failed_count


def record_login_attempt(username: str, ip_address: str, success: bool):
    from app import db
    from app.models import LoginAttempt

    db.session.add(
        LoginAttempt(
            username=(username or "").strip().lower()[:64],
            ip_address=(ip_address or "127.0.0.1")[:45],
            success=success,
        )
    )
    db.session.commit()


def create_user_session(user_id: int) -> str:
    """Создает запись активной сессии в БД для контроля и возможности отзыва."""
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


def revoke_all_user_sessions(user_id: int):
    """Принудительно отзывает все активные сессии пользователя."""
    from app import db
    from app.models import UserSession

    UserSession.query.filter_by(user_id=user_id, is_revoked=False).update({"is_revoked": True})
    db.session.commit()


def verify_active_session():
    """Проверяет, не была ли текущая сессия отозвана администратором или пользователем."""
    if not current_user.is_authenticated:
        return
    raw_token = session.get("sid")
    from app.models import UserSession, utcnow_naive

    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest() if raw_token else None
    sess = (
        UserSession.query.filter_by(session_token_hash=token_hash, user_id=current_user.id).first()
        if token_hash
        else None
    )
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


def apply_security_headers(response):
    """Устанавливает защитные HTTP-заголовки для всех ответов приложения."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    if request.path.startswith(("/profile", "/admin", "/staff", "/bookings")):
        response.headers["Cache-Control"] = "no-store, private"
    return response
