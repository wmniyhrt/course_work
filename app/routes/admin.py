from datetime import datetime, timedelta
from decimal import Decimal

from flask import Blueprint, Response, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from app import db
from app.analytics import bookings_csv, dashboard_analytics
from app.forms import AdminCreateUserForm, AdminEditUserForm, EquipmentForm, StudioForm
from app.models import AuditLog, Booking, Equipment, FeedbackMessage, Studio, User
from app.security import contains_xss, create_notification, log_security_event, revoke_all_user_sessions, role_required

admin_bp = Blueprint("admin", __name__)


STATUS_LABELS = {
    "pending": "Ожидает",
    "confirmed": "Подтверждено",
    "completed": "Завершено",
    "cancelled": "Отменено",
}


@admin_bp.route("/staff")
@login_required
@role_required("staff", "admin")
def staff_panel():
    status_filter = request.args.get("status", "all")
    search_q = request.args.get("q", "").strip()
    date_filter = request.args.get("date", "").strip()

    query = Booking.query.join(User, Booking.user_id == User.id).join(Studio, Booking.studio_id == Studio.id)
    if status_filter and status_filter != "all":
        query = query.filter(Booking.status == status_filter)
    if search_q:
        like_q = f"%{search_q}%"
        query = query.filter(
            or_(
                User.username.ilike(like_q),
                User.full_name.ilike(like_q),
                Studio.name.ilike(like_q),
            )
        )
    if date_filter:
        try:
            d = datetime.strptime(date_filter, "%Y-%m-%d").date()
            d_start = datetime.combine(d, datetime.min.time())
            d_end = d_start + timedelta(days=1)
            query = query.filter(Booking.start_time >= d_start, Booking.start_time < d_end)
        except ValueError:
            flash("Неверный формат даты фильтра.", "warning")

    bookings = query.order_by(Booking.start_time.desc()).limit(120).all()
    studios = Studio.query.order_by(Studio.id).all()

    staff_stats = {
        "total": Booking.query.count(),
        "pending": Booking.query.filter_by(status="pending").count(),
        "confirmed": Booking.query.filter_by(status="confirmed").count(),
        "completed": Booking.query.filter_by(status="completed").count(),
        "cancelled": Booking.query.filter_by(status="cancelled").count(),
    }

    return render_template(
        "staff_panel.html",
        bookings=bookings,
        studios=studios,
        status_filter=status_filter,
        search_q=search_q,
        date_filter=date_filter,
        staff_stats=staff_stats,
    )


@admin_bp.route("/staff/bookings/<int:booking_id>/status", methods=["POST"])
@login_required
@role_required("staff", "admin")
def update_booking_status(booking_id):
    booking = Booking.query.get_or_404(booking_id)
    new_status = request.form.get("status")
    if new_status not in ("pending", "confirmed", "completed", "cancelled"):
        flash("Недопустимый статус.", "danger")
        return redirect(url_for("admin.staff_panel"))

    old_status = booking.status
    allowed = {
        "pending": {"pending", "confirmed", "cancelled"},
        "confirmed": {"confirmed", "completed", "cancelled"},
        "completed": {"completed"},
        "cancelled": {"cancelled"},
    }
    if new_status not in allowed.get(old_status, set()):
        flash("Недопустимый переход статуса заявки.", "warning")
        return redirect(url_for("admin.staff_panel"))

    booking.status = new_status
    db.session.commit()

    if old_status != new_status:
        create_notification(
            booking.user_id,
            f"Статус брони #{booking.id} обновлён",
            f"Зал «{booking.studio.name}»: статус изменён на «{STATUS_LABELS.get(new_status, new_status)}».",
            "success" if new_status in ("confirmed", "completed") else "warning",
        )
    log_security_event(
        event_type="BOOKING_STATUS_CHANGED",
        details=f"Статус брони #{booking_id} изменен: {old_status} -> {new_status}",
        severity="INFO",
        user_id=current_user.id,
    )
    flash(f"Статус бронирования #{booking_id} изменён на «{STATUS_LABELS.get(new_status, new_status)}».", "success")
    return redirect(url_for("admin.staff_panel"))


@admin_bp.route("/admin")
@login_required
@role_required("admin")
def admin_panel():
    active_tab = request.args.get("tab", "overview")
    severity_filter = request.args.get("severity", "ALL")

    log_query = AuditLog.query
    if severity_filter != "ALL":
        log_query = log_query.filter_by(severity=severity_filter)

    logs = log_query.order_by(AuditLog.created_at.desc()).limit(100).all()
    users = User.query.order_by(User.id.asc()).limit(150).all()
    studios = Studio.query.order_by(Studio.id.asc()).all()
    equipment_list = Equipment.query.order_by(Equipment.category, Equipment.name).all()
    feedback_messages = FeedbackMessage.query.order_by(FeedbackMessage.created_at.desc()).limit(50).all()
    recent_bookings = Booking.query.order_by(Booking.created_at.desc()).limit(50).all()

    revenue = (
        db.session.query(func.coalesce(func.sum(Booking.total_price), 0))
        .filter(Booking.status.in_(["confirmed", "completed"]))
        .scalar()
    )
    popular_row = (
        db.session.query(Studio.name, func.count(Booking.id).label("cnt"))
        .join(Booking, Booking.studio_id == Studio.id)
        .filter(Booking.status != "cancelled")
        .group_by(Studio.id, Studio.name)
        .order_by(func.count(Booking.id).desc())
        .first()
    )
    stats = {
        "total_users": User.query.count(),
        "total_bookings": Booking.query.count(),
        "active_studios": Studio.query.filter_by(is_active=True).count(),
        "total_logs": AuditLog.query.count(),
        "warnings": AuditLog.query.filter(AuditLog.severity.in_(["WARNING", "CRITICAL"])).count(),
        "unread_feedback": FeedbackMessage.query.filter(FeedbackMessage.status != 'resolved').count(),
        "revenue": float(revenue or 0),
        "top_studio": popular_row[0] if popular_row else "—",
        "top_studio_count": popular_row[1] if popular_row else 0,
    }

    return render_template(
        "admin_panel.html",
        logs=logs,
        users=users,
        studios=studios,
        equipment_list=equipment_list,
        feedback_messages=feedback_messages,
        recent_bookings=recent_bookings,
        stats=stats,
        severity_filter=severity_filter,
        active_tab=active_tab,
        create_user_form=AdminCreateUserForm(),
        studio_form=StudioForm(),
        equipment_form=EquipmentForm(),
    )


@admin_bp.route("/admin/users/create", methods=["POST"])
@login_required
@role_required("admin")
def create_user():
    form = AdminCreateUserForm()
    if not form.validate_on_submit():
        flash("Ошибка валидации при создании пользователя. Проверьте все поля.", "danger")
        return redirect(url_for("admin.admin_panel", tab="users"))

    if any(contains_xss(v) for v in (form.username.data, form.full_name.data, form.phone.data)):
        log_security_event("XSS_ATTEMPT_BLOCKED", "XSS при создании пользователя админом", "CRITICAL", current_user.id)
        flash("Обнаружены недопустимые символы.", "danger")
        return redirect(url_for("admin.admin_panel", tab="users"))

    username = form.username.data.strip()
    email = form.email.data.strip().lower()
    if User.query.filter((User.username == username) | (User.email == email)).first():
        flash("Пользователь с таким логином или email уже существует.", "warning")
        return redirect(url_for("admin.admin_panel", tab="users"))

    user = User(
        username=username,
        email=email,
        full_name=form.full_name.data.strip(),
        role=form.role.data,
        is_active=True,
    )
    user.set_password(form.password.data)
    user.phone = form.phone.data.strip() if form.phone.data else None
    db.session.add(user)
    db.session.commit()
    log_security_event("ADMIN_USER_CREATED", f"Создан пользователь {user.username} ({user.role})", "INFO", current_user.id)
    flash(f"Пользователь {user.username} успешно создан.", "success")
    return redirect(url_for("admin.admin_panel", tab="users"))


@admin_bp.route("/admin/users/<int:user_id>/edit", methods=["GET", "POST"])
@login_required
@role_required("admin")
def edit_user(user_id):
    user = User.query.get_or_404(user_id)
    form = AdminEditUserForm(obj=user)
    if request.method == "GET":
        form.phone.data = user.phone

    if form.validate_on_submit():
        if any(contains_xss(v) for v in (form.full_name.data, form.phone.data)):
            flash("Обнаружены недопустимые символы.", "danger")
            return redirect(url_for("admin.edit_user", user_id=user.id))

        if user.id == current_user.id and (form.role.data != "admin" or not form.is_active.data):
            flash("Нельзя лишить себя прав администратора или заблокировать свою учётную запись.", "warning")
            return redirect(url_for("admin.edit_user", user_id=user.id))

        user.full_name = form.full_name.data.strip()
        user.email = form.email.data.strip().lower()
        user.phone = form.phone.data.strip() if form.phone.data else None
        user.role = form.role.data
        user.is_active = form.is_active.data
        if form.new_password.data:
            user.set_password(form.new_password.data)
            revoke_all_user_sessions(user.id)
            log_security_event("ADMIN_PASSWORD_RESET", f"Сброшен пароль пользователя {user.username}", "WARNING", current_user.id)

        db.session.commit()
        log_security_event("ADMIN_USER_UPDATED", f"Обновлён пользователь {user.username}", "INFO", current_user.id)
        flash(f"Данные пользователя {user.username} сохранены.", "success")
        return redirect(url_for("admin.admin_panel", tab="users"))

    return render_template("admin_edit_user.html", form=form, target_user=user)


@admin_bp.route("/admin/users/<int:user_id>/role", methods=["POST"])
@login_required
@role_required("admin")
def change_user_role(user_id):
    user = User.query.get_or_404(user_id)
    new_role = request.form.get("role")
    if new_role not in ("client", "staff", "admin"):
        flash("Недопустимая роль.", "danger")
        return redirect(url_for("admin.admin_panel", tab="users"))

    if user.id == current_user.id and new_role != "admin":
        flash("Нельзя лишить себя роли администратора.", "warning")
        return redirect(url_for("admin.admin_panel", tab="users"))

    old_role = user.role
    user.role = new_role
    db.session.commit()
    log_security_event(
        event_type="USER_ROLE_CHANGED",
        details=f"Роль пользователя {user.username} изменена: {old_role} -> {new_role}",
        severity="WARNING",
        user_id=current_user.id,
    )
    flash(f"Роль пользователя {user.username} обновлена на «{new_role}».", "success")
    return redirect(url_for("admin.admin_panel", tab="users"))


@admin_bp.route("/admin/users/<int:user_id>/toggle-active", methods=["POST"])
@login_required
@role_required("admin")
def toggle_user_active(user_id):
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        flash("Нельзя заблокировать собственную учётную запись.", "warning")
        return redirect(url_for("admin.admin_panel", tab="users"))

    user.is_active = not user.is_active
    if not user.is_active:
        revoke_all_user_sessions(user.id)
    db.session.commit()
    log_security_event(
        event_type="USER_STATUS_TOGGLED",
        details=f"Пользователь {user.username}: active={user.is_active}",
        severity="WARNING",
        user_id=current_user.id,
    )
    flash(f"Пользователь {user.username} {'разблокирован' if user.is_active else 'заблокирован (сессии отозваны)'}.", "info")
    return redirect(url_for("admin.admin_panel", tab="users"))


@admin_bp.route("/admin/users/<int:user_id>/revoke-sessions", methods=["POST"])
@login_required
@role_required("admin")
def revoke_user_sessions(user_id):
    user = User.query.get_or_404(user_id)
    revoke_all_user_sessions(user.id)
    log_security_event("ADMIN_SESSIONS_REVOKED", f"Принудительно отозваны все сессии {user.username}", "WARNING", current_user.id)
    flash(f"Все активные сессии пользователя {user.username} завершены.", "success")
    return redirect(url_for("admin.admin_panel", tab="users"))


@admin_bp.route("/admin/studios/create", methods=["POST"])
@login_required
@role_required("admin")
def create_studio():
    form = StudioForm()
    if not form.validate_on_submit():
        flash("Ошибка валидации при добавлении зала.", "danger")
        return redirect(url_for("admin.admin_panel", tab="studios"))

    if any(contains_xss(v) for v in (form.name.data, form.description.data)):
        flash("Обнаружены недопустимые символы.", "danger")
        return redirect(url_for("admin.admin_panel", tab="studios"))

    studio = Studio(
        name=form.name.data.strip(),
        description=form.description.data.strip(),
        hourly_rate=Decimal(form.hourly_rate.data),
        area_sqm=form.area_sqm.data,
        capacity=form.capacity.data,
        has_makeup_room=bool(form.has_makeup_room.data),
        makeup_room_fee=Decimal(form.makeup_room_fee.data),
        is_active=bool(form.is_active.data),
    )
    db.session.add(studio)
    db.session.commit()
    log_security_event("STUDIO_CREATED", f"Добавлен новый зал: {studio.name}", "INFO", current_user.id)
    flash(f"Зал «{studio.name}» добавлен.", "success")
    return redirect(url_for("admin.admin_panel", tab="studios"))


@admin_bp.route("/admin/studios/<int:studio_id>/edit", methods=["GET", "POST"])
@login_required
@role_required("admin")
def edit_studio(studio_id):
    studio = Studio.query.get_or_404(studio_id)
    form = StudioForm(obj=studio)
    if form.validate_on_submit():
        if any(contains_xss(v) for v in (form.name.data, form.description.data)):
            flash("Обнаружены недопустимые символы.", "danger")
            return redirect(url_for("admin.edit_studio", studio_id=studio.id))

        studio.name = form.name.data.strip()
        studio.description = form.description.data.strip()
        studio.hourly_rate = Decimal(form.hourly_rate.data)
        studio.area_sqm = form.area_sqm.data
        studio.capacity = form.capacity.data
        studio.has_makeup_room = bool(form.has_makeup_room.data)
        studio.makeup_room_fee = Decimal(form.makeup_room_fee.data)
        studio.is_active = bool(form.is_active.data)
        db.session.commit()
        log_security_event("STUDIO_UPDATED", f"Обновлён зал #{studio.id}: {studio.name}", "INFO", current_user.id)
        flash(f"Зал «{studio.name}» обновлён.", "success")
        return redirect(url_for("admin.admin_panel", tab="studios"))

    return render_template("admin_edit_studio.html", form=form, studio=studio)


@admin_bp.route("/admin/studios/<int:studio_id>/toggle", methods=["POST"])
@login_required
@role_required("admin")
def toggle_studio(studio_id):
    studio = Studio.query.get_or_404(studio_id)
    studio.is_active = not studio.is_active
    db.session.commit()
    log_security_event("STUDIO_TOGGLED", f"Зал '{studio.name}': active={studio.is_active}", "INFO", current_user.id)
    flash(f"Зал «{studio.name}» {'активирован' if studio.is_active else 'скрыт из каталога'}.", "info")
    return redirect(url_for("admin.admin_panel", tab="studios"))


@admin_bp.route("/admin/equipment/create", methods=["POST"])
@login_required
@role_required("admin")
def create_equipment():
    form = EquipmentForm()
    if not form.validate_on_submit():
        flash("Ошибка валидации при добавлении оборудования.", "danger")
        return redirect(url_for("admin.admin_panel", tab="equipment"))

    if any(contains_xss(v) for v in (form.name.data, form.category.data)):
        flash("Обнаружены недопустимые символы.", "danger")
        return redirect(url_for("admin.admin_panel", tab="equipment"))

    eq = Equipment(
        name=form.name.data.strip(),
        category=form.category.data.strip(),
        hourly_rate=Decimal(form.hourly_rate.data),
        quantity_total=form.quantity_total.data,
        is_active=bool(form.is_active.data),
    )
    db.session.add(eq)
    db.session.commit()
    log_security_event("EQUIPMENT_CREATED", f"Добавлено оборудование: {eq.name}", "INFO", current_user.id)
    flash(f"Оборудование «{eq.name}» добавлено.", "success")
    return redirect(url_for("admin.admin_panel", tab="equipment"))


@admin_bp.route("/admin/equipment/<int:eq_id>/toggle", methods=["POST"])
@login_required
@role_required("admin")
def toggle_equipment(eq_id):
    eq = Equipment.query.get_or_404(eq_id)
    eq.is_active = not eq.is_active
    db.session.commit()
    log_security_event("EQUIPMENT_TOGGLED", f"Оборудование '{eq.name}': active={eq.is_active}", "INFO", current_user.id)
    flash(f"Оборудование «{eq.name}» {'включено' if eq.is_active else 'отключено'}.", "info")
    return redirect(url_for("admin.admin_panel", tab="equipment"))


@admin_bp.route("/admin/feedback/<int:msg_id>/resolve", methods=["POST"])
@login_required
@role_required("admin")
def resolve_feedback(msg_id):
    msg = FeedbackMessage.query.get_or_404(msg_id)
    msg.status = 'resolved'
    db.session.commit()
    flash(f"Обращение #{msg.id} отмечено обработанным.", "success")
    return redirect(url_for("admin.admin_panel", tab="feedback"))


@admin_bp.route("/admin/analytics")
@login_required
@role_required("admin")
def analytics_dashboard():
    data = dashboard_analytics()
    return render_template("admin_analytics.html", analytics=data)


@admin_bp.route("/admin/analytics/export")
@login_required
@role_required("admin")
def export_analytics():
    data = bookings_csv()
    log_security_event("ANALYTICS_EXPORTED", "Выгружены агрегированные показатели без ПДн", "INFO", current_user.id)
    return Response(
        data,
        mimetype="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=photostudio_datalens.csv",
            "Cache-Control": "no-store",
        },
    )
