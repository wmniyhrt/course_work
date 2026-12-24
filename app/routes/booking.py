from datetime import datetime, timedelta
from decimal import Decimal

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from app import db
from app.forms import BookingForm, ChangePasswordForm, ProfileForm, ReviewForm
from app.models import (
    Booking,
    BookingEquipment,
    Equipment,
    FavoriteStudio,
    Notification,
    Review,
    Studio,
    UserSession,
    utcnow_naive,
)
from app.security import contains_xss, create_notification, log_security_event, role_required

booking_bp = Blueprint("booking", __name__)


def _studio_context(studio: Studio, form: BookingForm, equipment_list: list, target_date=None):
    day = target_date or form.booking_date.data or datetime.now().date()
    day_start = datetime.combine(day, datetime.min.time())
    day_end = day_start + timedelta(days=1)
    today_bookings = (
        Booking.query.filter(
            Booking.studio_id == studio.id,
            Booking.status != "cancelled",
            Booking.start_time < day_end,
            Booking.end_time > day_start,
        )
        .order_by(Booking.start_time.asc())
        .all()
    )
    reviews = Review.query.filter_by(studio_id=studio.id).order_by(Review.created_at.desc()).limit(20).all()
    is_favorite = False
    can_review = False
    already_reviewed = False
    if current_user.is_authenticated:
        is_favorite = FavoriteStudio.query.filter_by(user_id=current_user.id, studio_id=studio.id).first() is not None
        has_completed = (
            Booking.query.filter_by(user_id=current_user.id, studio_id=studio.id, status="completed").first()
            is not None
        )
        already_reviewed = Review.query.filter_by(user_id=current_user.id, studio_id=studio.id).first() is not None
        can_review = has_completed and not already_reviewed

    equipment_prices = {str(eq.id): float(eq.hourly_rate) for eq in equipment_list}
    equipment_names = {str(eq.id): eq.name for eq in equipment_list}
    return {
        "studio": studio,
        "form": form,
        "today_bookings": today_bookings,
        "today_iso": datetime.now().date().isoformat(),
        "equipment_list": equipment_list,
        "equipment_prices": equipment_prices,
        "equipment_names": equipment_names,
        "reviews": reviews,
        "review_form": ReviewForm(),
        "is_favorite": is_favorite,
        "can_review": can_review,
        "already_reviewed": already_reviewed,
    }


@booking_bp.route("/studios/<int:studio_id>", methods=["GET", "POST"])
def studio_detail(studio_id):
    studio = Studio.query.get_or_404(studio_id)
    if not studio.is_active:
        abort(404)

    form = BookingForm()
    if request.method == "GET":
        form.booking_date.data = datetime.now().date()
        form.equipment_id.data = 0

    equipment_list = Equipment.query.filter_by(is_active=True).order_by(Equipment.category, Equipment.name).all()
    form.equipment_id.choices = [(0, "— Без дополнительного оборудования —")] + [
        (eq.id, f"{eq.name} ({int(eq.hourly_rate)} ₽/час)") for eq in equipment_list
    ]

    if form.validate_on_submit():
        if not current_user.is_authenticated:
            flash("Для оформления бронирования необходимо войти в систему.", "warning")
            return redirect(url_for("auth.login", next=url_for("booking.studio_detail", studio_id=studio_id)))

        if contains_xss(form.notes.data):
            log_security_event(
                event_type="XSS_ATTEMPT_BLOCKED",
                details=f"Заблокирована попытка XSS в комментарии к бронированию зала #{studio_id}",
                severity="CRITICAL",
                user_id=current_user.id,
            )
            flash("В комментарии обнаружен потенциально опасный код (XSS). Заявка отклонена.", "danger")
            return render_template("studio_detail.html", **_studio_context(studio, form, equipment_list)), 400

        start_dt = datetime.combine(form.booking_date.data, datetime.min.time()) + timedelta(hours=form.start_hour.data)
        end_dt = start_dt + timedelta(hours=form.duration_hours.data)

        if start_dt < datetime.now():
            flash("Нельзя забронировать зал на прошедшее время.", "warning")
            return render_template("studio_detail.html", **_studio_context(studio, form, equipment_list))

        if end_dt.date() != form.booking_date.data or end_dt.hour > 23 or (end_dt.hour == 23 and end_dt.minute > 0):
            flash("Время окончания аренды должно быть в пределах рабочего дня студии (08:00–23:00).", "warning")
            return render_template("studio_detail.html", **_studio_context(studio, form, equipment_list))

        # КЛЮЧЕВОЙ МЕХАНИЗМ ИБ:
        # Предотвращение двойного бронирования с помощью транзакции и блокировки строки зала (FOR UPDATE)
        try:
            if db.engine.dialect.name == "sqlite":
                db.session.rollback()
                db.session.execute(text("BEGIN IMMEDIATE"))

            locked_studio = db.session.query(Studio).filter_by(id=studio_id).with_for_update().first()
            if not locked_studio or not locked_studio.is_active:
                db.session.rollback()
                flash("Зал временно недоступен для бронирования.", "danger")
                return redirect(url_for("main.index"))

            conflict = (
                db.session.query(Booking)
                .filter(
                    Booking.studio_id == studio_id,
                    Booking.status != "cancelled",
                    Booking.start_time < end_dt,
                    Booking.end_time > start_dt,
                )
                .first()
            )
            if conflict:
                db.session.rollback()
                log_security_event(
                    event_type="DOUBLE_BOOKING_PREVENTED",
                    details=f"Предотвращено двойное бронирование зала '{studio.name}' на {start_dt} - {end_dt}",
                    severity="WARNING",
                    user_id=current_user.id,
                )
                flash("Выбранное время уже занято! Двойное бронирование заблокировано транзакцией БД.", "danger")
                return render_template("studio_detail.html", **_studio_context(studio, form, equipment_list)), 409

            duration = Decimal(form.duration_hours.data)
            total_price = locked_studio.hourly_rate * duration

            needs_makeup = bool(form.needs_makeup_room.data and locked_studio.has_makeup_room)
            if needs_makeup:
                total_price += locked_studio.makeup_room_fee

            # Сбор списка оборудования (поддержка нескольких разных позиций + обратная совместимость)
            raw_ids = request.form.getlist("equipment_ids[]")
            raw_qtys = request.form.getlist("equipment_qtys[]")
            requested_equipment: dict[int, int] = {}
            if raw_ids:
                for idx, raw_id in enumerate(raw_ids):
                    try:
                        eq_id = int(raw_id or 0)
                        qty = int(raw_qtys[idx] if idx < len(raw_qtys) and raw_qtys[idx] else 1)
                    except (ValueError, TypeError):
                        continue
                    if eq_id > 0:
                        if qty < 1 or qty > 20:
                            db.session.rollback()
                            flash("Количество каждой позиции оборудования должно быть от 1 до 20.", "warning")
                            return render_template("studio_detail.html", **_studio_context(studio, form, equipment_list))
                        requested_equipment[eq_id] = requested_equipment.get(eq_id, 0) + qty
            else:
                selected_eq_id = form.equipment_id.data or 0
                selected_qty = form.equipment_qty.data or 1
                if selected_eq_id > 0:
                    requested_equipment[selected_eq_id] = selected_qty

            locked_equipment: list[tuple[Equipment, int]] = []
            for eq_id in sorted(requested_equipment.keys()):
                qty = requested_equipment[eq_id]
                eq_obj = db.session.query(Equipment).filter_by(id=eq_id).with_for_update().first()
                if not eq_obj or not eq_obj.is_active:
                    db.session.rollback()
                    flash("Одна из выбранных позиций оборудования недоступна.", "danger")
                    return render_template("studio_detail.html", **_studio_context(studio, form, equipment_list))

                overlapping_eq = (
                    db.session.query(db.func.coalesce(db.func.sum(BookingEquipment.quantity), 0))
                    .join(Booking, Booking.id == BookingEquipment.booking_id)
                    .filter(
                        BookingEquipment.equipment_id == eq_obj.id,
                        Booking.status != "cancelled",
                        Booking.start_time < end_dt,
                        Booking.end_time > start_dt,
                    )
                    .scalar()
                )
                if overlapping_eq + qty > eq_obj.quantity_total:
                    available = max(0, eq_obj.quantity_total - overlapping_eq)
                    db.session.rollback()
                    flash(
                        f"Недостаточно оборудования «{eq_obj.name}» на выбранное время (доступно: {available} шт.).",
                        "warning",
                    )
                    return render_template("studio_detail.html", **_studio_context(studio, form, equipment_list)), 409

                total_price += eq_obj.hourly_rate * duration * qty
                locked_equipment.append((eq_obj, qty))

            new_booking = Booking(
                user_id=current_user.id,
                studio_id=studio.id,
                start_time=start_dt,
                end_time=end_dt,
                needs_makeup_room=needs_makeup,
                status="pending",
                total_price=total_price,
                notes=form.notes.data.strip() if form.notes.data else None,
            )
            db.session.add(new_booking)
            db.session.flush()

            for eq_obj, qty in locked_equipment:
                db.session.add(
                    BookingEquipment(
                        booking_id=new_booking.id,
                        equipment_id=eq_obj.id,
                        quantity=qty,
                    )
                )

            db.session.commit()
            create_notification(
                current_user.id,
                f"Заявка #{new_booking.id} создана",
                f"Зал «{studio.name}» на {start_dt.strftime('%d.%m.%Y %H:%M')}–{end_dt.strftime('%H:%M')}. Итого: {total_price:.2f} ₽. Ожидает подтверждения.",
                "success",
            )
            log_security_event(
                event_type="BOOKING_CREATED",
                details=f"Создана бронь #{new_booking.id} в зале '{studio.name}' на {start_dt}",
                severity="INFO",
                user_id=current_user.id,
            )
            flash(
                f"Бронирование #{new_booking.id} успешно создано! Зал «{studio.name}», "
                f"{start_dt.strftime('%d.%m.%Y %H:%M')}–{end_dt.strftime('%H:%M')}. Итого: {total_price:.2f} ₽.",
                "success",
            )
            return redirect(url_for("booking.profile", highlight=new_booking.id))

        except (IntegrityError, OperationalError):
            db.session.rollback()
            flash("Ошибка целостности данных при бронировании. Повторите попытку.", "danger")

    return render_template("studio_detail.html", **_studio_context(studio, form, equipment_list))


@booking_bp.route("/studios/<int:studio_id>/review", methods=["POST"])
@login_required
def add_review(studio_id):
    studio = Studio.query.filter_by(id=studio_id, is_active=True).first_or_404()
    form = ReviewForm()
    if not form.validate_on_submit():
        flash("Проверьте корректность оценки и текста отзыва (минимум 5 символов).", "warning")
        return redirect(url_for("booking.studio_detail", studio_id=studio_id) + "#reviews")

    if contains_xss(form.comment.data):
        log_security_event(
            event_type="XSS_ATTEMPT_BLOCKED",
            details=f"Попытка XSS в отзыве к залу #{studio_id}",
            severity="CRITICAL",
            user_id=current_user.id,
        )
        flash("В отзыве обнаружены недопустимые символы (XSS).", "danger")
        return redirect(url_for("booking.studio_detail", studio_id=studio_id) + "#reviews")

    has_completed = (
        Booking.query.filter_by(user_id=current_user.id, studio_id=studio_id, status="completed").first()
        is not None
    )
    if not has_completed:
        flash("Оставить отзыв можно только после завершённого бронирования этого зала.", "warning")
        return redirect(url_for("booking.studio_detail", studio_id=studio_id) + "#reviews")

    existing = Review.query.filter_by(user_id=current_user.id, studio_id=studio_id).first()
    if existing:
        flash("Вы уже оставили отзыв для этого зала.", "info")
        return redirect(url_for("booking.studio_detail", studio_id=studio_id) + "#reviews")

    review = Review(
        user_id=current_user.id,
        studio_id=studio_id,
        rating=form.rating.data,
        comment=form.comment.data.strip(),
    )
    db.session.add(review)
    db.session.commit()
    log_security_event("REVIEW_ADDED", f"Добавлен отзыв (оценка {review.rating}) к залу #{studio_id}", "INFO", current_user.id)
    flash("Спасибо за ваш отзыв! Он опубликован на странице зала.", "success")
    return redirect(url_for("booking.studio_detail", studio_id=studio_id) + "#reviews")


@booking_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    form = ProfileForm(obj=current_user)
    pw_form = ChangePasswordForm()
    active_tab = request.args.get("tab", "bookings")
    highlight_id = request.args.get("highlight", type=int)

    if request.method == "GET":
        form.phone.data = current_user.phone
        form.passport.data = current_user.passport

    if request.method == "POST":
        action = request.form.get("action", "profile")
        if action == "password":
            active_tab = "security"
            if pw_form.validate_on_submit():
                if not current_user.check_password(pw_form.current_password.data):
                    flash("Неверный текущий пароль.", "danger")
                else:
                    current_user.set_password(pw_form.new_password.data)
                    db.session.commit()
                    log_security_event("PASSWORD_CHANGED", "Пользователь изменил пароль", "WARNING", current_user.id)
                    create_notification(
                        current_user.id,
                        "Пароль изменён",
                        "Пароль вашей учётной записи успешно обновлён.",
                        "info",
                    )
                    flash("Пароль успешно изменён.", "success")
                    return redirect(url_for("booking.profile", tab="security"))
        elif form.validate_on_submit():
            if any(contains_xss(v) for v in (form.full_name.data, form.phone.data, form.passport.data)):
                log_security_event("XSS_ATTEMPT_BLOCKED", "Попытка XSS при обновлении профиля", "CRITICAL", current_user.id)
                flash("Обнаружены недопустимые символы (XSS). Обновление заблокировано.", "danger")
                return redirect(url_for("booking.profile", tab="settings"))

            current_user.full_name = form.full_name.data.strip()
            current_user.phone = form.phone.data.strip() if form.phone.data else None
            current_user.passport = form.passport.data.strip() if form.passport.data else None
            db.session.commit()

            log_security_event("PROFILE_UPDATED", "Обновлены зашифрованные персональные данные профиля", "INFO", current_user.id)
            flash("Профиль обновлён. Конфиденциальные поля зашифрованы перед записью в БД.", "success")
            return redirect(url_for("booking.profile", tab="settings"))

    my_bookings = (
        Booking.query.filter_by(user_id=current_user.id)
        .order_by(Booking.created_at.desc())
        .limit(100)
        .all()
    )
    active_bookings = [b for b in my_bookings if b.status in ("pending", "confirmed")]
    completed_bookings = [b for b in my_bookings if b.status == "completed"]
    cancelled_bookings = [b for b in my_bookings if b.status == "cancelled"]

    favorites = (
        Studio.query.join(FavoriteStudio, FavoriteStudio.studio_id == Studio.id)
        .filter(FavoriteStudio.user_id == current_user.id, Studio.is_active == True)
        .order_by(FavoriteStudio.created_at.desc())
        .all()
    )
    notifications = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(30)
        .all()
    )
    active_sessions = (
        UserSession.query.filter_by(user_id=current_user.id, is_revoked=False)
        .filter(UserSession.expires_at > utcnow_naive())
        .order_by(UserSession.created_at.desc())
        .all()
    )
    total_spent = sum(float(b.total_price) for b in completed_bookings)

    return render_template(
        "profile.html",
        form=form,
        pw_form=pw_form,
        my_bookings=my_bookings,
        active_bookings=active_bookings,
        completed_bookings=completed_bookings,
        cancelled_bookings=cancelled_bookings,
        favorites=favorites,
        notifications=notifications,
        active_sessions=active_sessions,
        active_tab=active_tab,
        highlight_id=highlight_id,
        total_spent=total_spent,
    )


@booking_bp.route("/notifications/read-all", methods=["POST"])
@login_required
def read_all_notifications():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    flash("Все уведомления отмечены прочитанными.", "info")
    return redirect(url_for("booking.profile", tab="notifications"))


@booking_bp.route("/bookings/<int:booking_id>/cancel", methods=["POST"])
@login_required
@role_required("client", "staff", "admin")
def cancel_booking(booking_id):
    booking = Booking.query.get_or_404(booking_id)
    if booking.user_id != current_user.id and current_user.role not in ("staff", "admin"):
        log_security_event(
            event_type="UNAUTHORIZED_ACCESS_ATTEMPT",
            details=f"Попытка отменить чужую бронь #{booking_id}",
            severity="WARNING",
            user_id=current_user.id,
        )
        flash("Вы не можете отменить чужое бронирование.", "danger")
        abort(403)

    if booking.status not in ("pending", "confirmed"):
        flash("Эту заявку уже нельзя отменить.", "warning")
        return redirect(url_for("booking.profile"))

    booking.status = "cancelled"
    db.session.commit()
    create_notification(
        booking.user_id,
        f"Бронь #{booking.id} отменена",
        f"Бронирование зала «{booking.studio.name}» на {booking.start_time.strftime('%d.%m.%Y %H:%M')} отменено.",
        "warning",
    )
    log_security_event("BOOKING_CANCELLED", f"Бронь #{booking_id} отменена", "INFO", current_user.id)
    flash(f"Бронирование #{booking_id} отменено.", "info")
    return redirect(url_for("booking.profile"))


@booking_bp.route("/bookings/<int:booking_id>/pdf")
@login_required
def booking_receipt(booking_id):
    booking = Booking.query.get_or_404(booking_id)
    if booking.user_id != current_user.id and current_user.role not in ("staff", "admin"):
        log_security_event(
            event_type="UNAUTHORIZED_ACCESS_ATTEMPT",
            details=f"Попытка просмотра квитанции чужой брони #{booking_id}",
            severity="WARNING",
            user_id=current_user.id,
        )
        abort(403)

    duration_hours = max(1, int((booking.end_time - booking.start_time).total_seconds() // 3600))
    studio_cost = booking.studio.hourly_rate * duration_hours
    makeup_cost = booking.studio.makeup_room_fee if booking.needs_makeup_room else Decimal("0.00")
    equipment_items = []
    equipment_total = Decimal("0.00")
    for item in booking.equipment_items:
        line_cost = item.equipment.hourly_rate * duration_hours * item.quantity
        equipment_total += line_cost
        equipment_items.append({"item": item, "cost": line_cost})

    return render_template(
        "booking_receipt.html",
        booking=booking,
        duration_hours=duration_hours,
        studio_cost=studio_cost,
        makeup_cost=makeup_cost,
        equipment_items=equipment_items,
        equipment_total=equipment_total,
    )
