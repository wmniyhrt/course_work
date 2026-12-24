import hashlib
from urllib.parse import urlsplit

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy.exc import IntegrityError

from app import db
from app.forms import LoginForm, RegisterForm
from app.models import User, UserSession
from app.security import (
    check_login_rate_limit,
    contains_xss,
    create_notification,
    create_user_session,
    log_security_event,
    record_login_attempt,
)

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("main.index"))

    form = RegisterForm()
    if form.validate_on_submit():
        for field_val in (form.username.data, form.full_name.data, form.phone.data, form.passport.data):
            if contains_xss(field_val):
                log_security_event(
                    event_type="XSS_ATTEMPT_BLOCKED",
                    details=f"Заблокирована попытка XSS при регистрации (username={form.username.data})",
                    severity="CRITICAL",
                )
                flash("Обнаружены недопустимые символы (возможная XSS-атака). Действие заблокировано.", "danger")
                return render_template("register.html", form=form), 400

        username = form.username.data.strip()
        email = form.email.data.strip().lower()
        if User.query.filter((User.username == username) | (User.email == email)).first():
            flash("Пользователь с таким логином или email уже существует.", "warning")
            return render_template("register.html", form=form)

        user = User(
            username=username,
            email=email,
            full_name=form.full_name.data.strip(),
            role="client",
        )
        user.set_password(form.password.data)
        user.phone = form.phone.data.strip() if form.phone.data else None
        user.passport = form.passport.data.strip() if form.passport.data else None

        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Пользователь с таким логином или email уже существует.", "warning")
            return render_template("register.html", form=form), 409

        create_notification(
            user.id,
            "Добро пожаловать в PhotoStudio IS",
            "Ваш аккаунт успешно создан. Персональные данные защищены шифрованием Fernet (AES-128).",
            "success",
        )
        log_security_event("USER_REGISTERED", f"Зарегистрирован новый клиент: {user.username}", "INFO", user.id)
        flash("Регистрация прошла успешно! Ваши персональные данные зашифрованы в БД.", "success")
        return redirect(url_for("auth.login"))

    return render_template("register.html", form=form)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.index"))

    form = LoginForm()
    if form.validate_on_submit():
        username = form.username.data.strip()
        ip_address = request.remote_addr or "unknown"

        is_blocked, retry_after = check_login_rate_limit(username, ip_address)
        if is_blocked:
            log_security_event(
                event_type="RATE_LIMIT_LOCKOUT",
                details=f"Временная блокировка входа (brute-force) для логина '{username}' с IP {ip_address}",
                severity="CRITICAL",
            )
            flash(
                f"Слишком много неудачных попыток входа. Повторите попытку через {max(1, retry_after // 60)} мин.",
                "danger",
            )
            resp = render_template("login.html", form=form, locked_seconds=retry_after)
            return resp, 429, {"Retry-After": str(retry_after)}

        user = User.query.filter_by(username=username).first()
        if not user or not user.check_password(form.password.data):
            record_login_attempt(username, ip_address, success=False)
            log_security_event(
                event_type="FAILED_LOGIN",
                details=f"Неудачная попытка входа для логина '{username}'",
                severity="WARNING",
            )
            flash("Неверный логин или пароль.", "danger")
            return render_template("login.html", form=form), 401

        if not user.is_active:
            record_login_attempt(username, ip_address, success=False)
            flash("Учётная запись заблокирована администратором.", "danger")
            return render_template("login.html", form=form), 403

        record_login_attempt(username, ip_address, success=True)
        login_user(user)
        create_user_session(user.id)
        log_security_event("USER_LOGIN", f"Успешный вход в систему ({user.role})", "INFO", user.id)
        flash(f"Добро пожаловать, {user.full_name}!", "success")

        next_page = request.args.get("next")
        if next_page:
            parsed = urlsplit(next_page)
            if (
                not parsed.scheme
                and not parsed.netloc
                and next_page.startswith("/")
                and not next_page.startswith("//")
                and "\\" not in next_page
            ):
                return redirect(next_page)
        return redirect(url_for("main.index"))

    return render_template("login.html", form=form)


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    raw_token = session.get("sid")
    if raw_token:
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        sess = UserSession.query.filter_by(session_token_hash=token_hash, user_id=current_user.id).first()
        if sess:
            sess.is_revoked = True
            db.session.commit()

    log_security_event("USER_LOGOUT", f"Выход пользователя {current_user.username}", "INFO", current_user.id)
    logout_user()
    session.clear()
    flash("Вы вышли из системы.", "info")
    return redirect(url_for("main.index"))


@auth_bp.route("/sessions/<int:session_id>/revoke", methods=["POST"])
@login_required
def revoke_session(session_id):
    sess = UserSession.query.filter_by(id=session_id, user_id=current_user.id).first_or_404()
    sess.is_revoked = True
    db.session.commit()
    log_security_event("SESSION_REVOKED", f"Пользователь отозвал сессию #{session_id}", "INFO", current_user.id)
    flash("Выбранная сессия завершена.", "success")
    return redirect(url_for("booking.profile", tab="security"))
