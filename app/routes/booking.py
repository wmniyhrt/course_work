from datetime import datetime, timedelta
from decimal import Decimal

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy import text

from app import db
from app.forms import BookingForm, ProfileForm
from app.models import Booking, BookingEquipment, Equipment, Studio, UserSession, utcnow_naive
from app.security import contains_xss, log_security_event, role_required

booking_bp = Blueprint("booking", __name__)


@booking_bp.route("/studios/<int:studio_id>", methods=["GET", "POST"])
def studio_detail(studio_id):
    studio = Studio.query.get_or_404(studio_id)
    if not studio.is_active:
        abort(404)
    form = BookingForm()
    if request.method == "GET":
        form.booking_date.data = datetime.now().date()
        form.equipment_id.data = 0

    equipment_list = Equipment.query.filter_by(is_active=True).order_by(Equipment.name).all()
    form.equipment_id.choices = [(0, "— Без дополнительного оборудования —")] + [
        (eq.id, f"{eq.name} ({eq.hourly_rate} руб./час)") for eq in equipment_list
    ]

    today = form.booking_date.data or datetime.now().date()
    day_start = datetime.combine(today, datetime.min.time())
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

    if form.validate_on_submit():
        if not current_user.is_authenticated:
            flash("Для оформления бронирования необходимо войти в систему.", "warning")
            return redirect(url_for("auth.login"))

        if contains_xss(form.notes.data):
            log_security_event(
                event_type="XSS_ATTEMPT_BLOCKED",
                details=f"Заблокирована попытка XSS в комментарии к бронированию зала #{studio_id}",
                severity="CRITICAL",
                user_id=current_user.id,
            )
            flash("В комментарии обнаружен потенциально опасный код (XSS). Заявка отклонена.", "danger")
            return render_template("studio_detail.html", studio=studio, form=form, today_bookings=today_bookings, today_iso=datetime.now().date().isoformat()), 400

        start_dt = datetime.combine(form.booking_date.data, datetime.min.time()) + timedelta(hours=form.start_hour.data)
        end_dt = start_dt + timedelta(hours=form.duration_hours.data)

        if start_dt < datetime.now():
            flash("Нельзя забронировать зал на прошедшее время.", "warning")
            return render_template("studio_detail.html", studio=studio, form=form, today_bookings=today_bookings, today_iso=datetime.now().date().isoformat())

        # КЛЮЧЕВОЙ МЕХАНИЗМ ИБ (вариант Одинокова А.Р.):
        # Предотвращение двойного бронирования с помощью транзакции и блокировки строки зала (FOR UPDATE)
        try:
            if db.engine.dialect.name == "sqlite":
                # SQLite игнорирует FOR UPDATE: захватываем блокировку записи до проверки.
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
                return render_template("studio_detail.html", studio=studio, form=form, today_bookings=today_bookings, today_iso=datetime.now().date().isoformat()), 409

            duration = Decimal(form.duration_hours.data)
            total_price = locked_studio.hourly_rate * duration

            needs_makeup = bool(form.needs_makeup_room.data and locked_studio.has_makeup_room)
            if needs_makeup:
                total_price += locked_studio.makeup_room_fee

            selected_eq_id = form.equipment_id.data or 0
            selected_qty = form.equipment_qty.data or 1
            eq_obj = None

            if selected_eq_id > 0:
                eq_obj = db.session.query(Equipment).filter_by(id=selected_eq_id).with_for_update().first()
                if not eq_obj or not eq_obj.is_active:
                    db.session.rollback()
                    flash("Выбранное оборудование недоступно.", "danger")
                    return render_template("studio_detail.html", studio=studio, form=form, today_bookings=today_bookings, today_iso=datetime.now().date().isoformat())

                # Подсчет уже занятых единиц оборудования в этот интервал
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
                if overlapping_eq + selected_qty > eq_obj.quantity_total:
                    db.session.rollback()
                    flash(f"Недостаточно оборудования '{eq_obj.name}' на выбранное время.", "warning")
                    return render_template("studio_detail.html", studio=studio, form=form, today_bookings=today_bookings, today_iso=datetime.now().date().isoformat()), 409

                total_price += eq_obj.hourly_rate * duration * selected_qty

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

            if eq_obj:
                db.session.add(
                    BookingEquipment(
                        booking_id=new_booking.id,
                        equipment_id=eq_obj.id,
                        quantity=selected_qty,
                    )
                )

            db.session.commit()
            log_security_event(
                event_type="BOOKING_CREATED",
                details=f"Создана бронь #{new_booking.id} в зале '{studio.name}' на {start_dt}",
                severity="INFO",
                user_id=current_user.id,
            )
            flash(f"Бронирование #{new_booking.id} успешно создано! Сумма: {total_price} руб.", "success")
            return redirect(url_for("booking.profile"))

        except (IntegrityError, OperationalError):
            db.session.rollback()
            flash("Ошибка целостности данных при бронировании. Повторите попытку.", "danger")

    return render_template("studio_detail.html", studio=studio, form=form, today_bookings=today_bookings, today_iso=datetime.now().date().isoformat())


@booking_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    form = ProfileForm(obj=current_user)
    if request.method == "GET":
        form.phone.data = current_user.phone
        form.passport.data = current_user.passport

    if form.validate_on_submit():
        if any(contains_xss(v) for v in (form.full_name.data, form.phone.data, form.passport.data)):
            log_security_event("XSS_ATTEMPT_BLOCKED", "Попытка XSS при обновлении профиля", "CRITICAL", current_user.id)
            flash("Обнаружены недопустимые символы (XSS). Обновление заблокировано.", "danger")
            return redirect(url_for("booking.profile"))

        current_user.full_name = form.full_name.data.strip()
        current_user.phone = form.phone.data.strip() if form.phone.data else None
        current_user.passport = form.passport.data.strip() if form.passport.data else None
        db.session.commit()

        log_security_event("PROFILE_UPDATED", "Обновлены зашифрованные персональные данные профиля", "INFO", current_user.id)
        flash("Профиль обновлен. Конфиденциальные поля зашифрованы перед записью в БД.", "success")
        return redirect(url_for("booking.profile"))

    my_bookings = (
        Booking.query.filter_by(user_id=current_user.id)
        .order_by(Booking.created_at.desc())
        .limit(50)
        .all()
    )
    active_sessions = (
        UserSession.query.filter_by(user_id=current_user.id, is_revoked=False).filter(UserSession.expires_at > utcnow_naive())
        .order_by(UserSession.created_at.desc())
        .all()
    )
    return render_template(
        "profile.html",
        form=form,
        my_bookings=my_bookings,
        active_sessions=active_sessions,
    )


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
    log_security_event("BOOKING_CANCELLED", f"Бронь #{booking_id} отменена", "INFO", current_user.id)
    flash(f"Бронирование #{booking_id} отменено.", "info")
    return redirect(url_for("booking.profile"))
