from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from app import db
from app.forms import FeedbackForm
from app.models import Booking, Equipment, FavoriteStudio, FeedbackMessage, Review, Studio
from app.security import contains_xss, log_security_event

main_bp = Blueprint("main", __name__)


def _parse_decimal(raw_val: str | None) -> Decimal | None:
    if not raw_val:
        return None
    try:
        val = Decimal(raw_val.strip())
        return val if val >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def _parse_int(raw_val: str | None) -> int | None:
    if not raw_val:
        return None
    try:
        val = int(raw_val.strip())
        return val if val >= 0 else None
    except ValueError:
        return None


@main_bp.route("/")
def index():
    search_q = request.args.get("q", "").strip()
    makeup_only = request.args.get("makeup", "") == "1"
    min_price_raw = request.args.get("min_price", "").strip()
    max_price_raw = request.args.get("max_price", "").strip()
    min_area_raw = request.args.get("min_area", "").strip()
    min_capacity_raw = request.args.get("min_capacity", "").strip()
    sort_by = request.args.get("sort", "default").strip()

    min_price = _parse_decimal(min_price_raw)
    max_price = _parse_decimal(max_price_raw)
    min_area = _parse_int(min_area_raw)
    min_capacity = _parse_int(min_capacity_raw)

    query = Studio.query.filter_by(is_active=True)

    if search_q:
        like_term = f"%{search_q}%"
        query = query.filter(or_(Studio.name.ilike(like_term), Studio.description.ilike(like_term)))
    if makeup_only:
        query = query.filter_by(has_makeup_room=True)
    if min_price is not None:
        query = query.filter(Studio.hourly_rate >= min_price)
    if max_price is not None:
        query = query.filter(Studio.hourly_rate <= max_price)
    if min_area is not None:
        query = query.filter(Studio.area_sqm >= min_area)
    if min_capacity is not None:
        query = query.filter(Studio.capacity >= min_capacity)

    if sort_by == "price_asc":
        studios = query.order_by(Studio.hourly_rate.asc(), Studio.id.asc()).all()
    elif sort_by == "price_desc":
        studios = query.order_by(Studio.hourly_rate.desc(), Studio.id.asc()).all()
    elif sort_by == "area_desc":
        studios = query.order_by(Studio.area_sqm.desc(), Studio.id.asc()).all()
    elif sort_by == "popular":
        pop_subq = (
            db.session.query(Booking.studio_id, func.count(Booking.id).label("bcnt"))
            .filter(Booking.status != "cancelled")
            .group_by(Booking.studio_id)
            .subquery()
        )
        studios = (
            query.outerjoin(pop_subq, Studio.id == pop_subq.c.studio_id)
            .order_by(func.coalesce(pop_subq.c.bcnt, 0).desc(), Studio.id.asc())
            .all()
        )
    else:
        studios = query.order_by(Studio.id.asc()).all()

    favorite_ids = set()
    if current_user.is_authenticated:
        favorite_ids = {
            f.studio_id for f in FavoriteStudio.query.filter_by(user_id=current_user.id).all()
        }

    equipment_list = Equipment.query.filter_by(is_active=True).order_by(Equipment.category, Equipment.name).all()
    total_bookings_count = Booking.query.count()
    total_studios_count = Studio.query.filter_by(is_active=True).count()
    recent_reviews = (
        Review.query.order_by(Review.created_at.desc()).limit(3).all()
    )

    filters = {
        "q": search_q,
        "makeup": makeup_only,
        "min_price": min_price_raw,
        "max_price": max_price_raw,
        "min_area": min_area_raw,
        "min_capacity": min_capacity_raw,
        "sort": sort_by,
    }
    active_filters_count = sum(
        1 for k in ("q", "min_price", "max_price", "min_area", "min_capacity") if filters[k]
    ) + (1 if makeup_only else 0)

    return render_template(
        "index.html",
        studios=studios,
        equipment_list=equipment_list,
        total_bookings_count=total_bookings_count,
        total_studios_count=total_studios_count,
        favorite_ids=favorite_ids,
        recent_reviews=recent_reviews,
        search_q=search_q,
        makeup_only=makeup_only,
        filters=filters,
        active_filters_count=active_filters_count,
    )


@main_bp.route("/studios/<int:studio_id>/favorite", methods=["POST"])
@login_required
def toggle_favorite(studio_id):
    studio = Studio.query.filter_by(id=studio_id, is_active=True).first_or_404()
    fav = FavoriteStudio.query.filter_by(user_id=current_user.id, studio_id=studio.id).first()
    if fav:
        db.session.delete(fav)
        db.session.commit()
        is_fav = False
        msg = f"Зал «{studio.name}» удалён из избранного."
    else:
        db.session.add(FavoriteStudio(user_id=current_user.id, studio_id=studio.id))
        db.session.commit()
        is_fav = True
        msg = f"Зал «{studio.name}» добавлен в избранное."

    if request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.is_json:
        return jsonify({"ok": True, "is_favorite": is_fav, "message": msg})

    flash(msg, "info" if not is_fav else "success")
    next_url = request.referrer or url_for("main.index")
    if next_url.startswith(request.host_url):
        return redirect(next_url)
    return redirect(url_for("main.index"))


@main_bp.route("/services")
def services():
    studios = Studio.query.filter_by(is_active=True).order_by(Studio.hourly_rate.asc()).all()
    equipment_list = Equipment.query.filter_by(is_active=True).order_by(Equipment.category, Equipment.name).all()
    categories = {}
    for eq in equipment_list:
        categories.setdefault(eq.category, []).append(eq)
    return render_template("services.html", studios=studios, equipment_categories=categories, equipment_list=equipment_list)


@main_bp.route("/faq")
def faq():
    return render_template("faq.html")


@main_bp.route("/rules")
def rules():
    return render_template("rules.html")


@main_bp.route("/contacts", methods=["GET", "POST"])
def contacts():
    form = FeedbackForm()
    if request.method == "GET" and current_user.is_authenticated:
        form.name.data = current_user.full_name
        form.email.data = current_user.email

    if form.validate_on_submit():
        if any(contains_xss(v) for v in (form.name.data, form.subject.data, form.message.data)):
            log_security_event(
                event_type="XSS_ATTEMPT_BLOCKED",
                details="Заблокирована попытка XSS в форме обратной связи (/contacts)",
                severity="CRITICAL",
                user_id=current_user.id if current_user.is_authenticated else None,
            )
            flash("В тексте обращения обнаружены недопустимые символы. Сообщение отклонено.", "danger")
            return render_template("contacts.html", form=form), 400

        msg = FeedbackMessage(
            name=form.name.data.strip(),
            email=form.email.data.strip().lower(),
            subject=form.subject.data.strip(),
            message=form.message.data.strip(),
        )
        db.session.add(msg)
        db.session.commit()
        log_security_event(
            event_type="FEEDBACK_SUBMITTED",
            details=f"Новое обращение #{msg.id}: {msg.subject[:60]}",
            severity="INFO",
            user_id=current_user.id if current_user.is_authenticated else None,
        )
        flash("Спасибо! Ваше сообщение отправлено — администратор свяжется с вами в ближайшее время.", "success")
        return redirect(url_for("main.contacts"))

    return render_template("contacts.html", form=form)


@main_bp.route("/api/studios/<int:studio_id>/schedule")
def studio_schedule_api(studio_id):
    """Возвращает занятые интервалы зала на указанную дату (для календаря залов)."""
    if not Studio.query.filter_by(id=studio_id, is_active=True).first():
        return jsonify({"error": "Зал не найден"}), 404
    date_str = request.args.get("date")
    try:
        target_date = datetime.strptime(date_str, "%Y-%m-%d").date() if date_str else datetime.now().date()
    except ValueError:
        return jsonify({"error": "Неверный формат даты"}), 400

    day_start = datetime.combine(target_date, datetime.min.time())
    day_end = day_start + timedelta(days=1)

    bookings = (
        Booking.query.filter(
            Booking.studio_id == studio_id,
            Booking.status != "cancelled",
            Booking.start_time < day_end,
            Booking.end_time > day_start,
        )
        .order_by(Booking.start_time.asc())
        .all()
    )

    slots = [
        {
            "start": max(b.start_time, day_start).strftime("%H:%M"),
            "end": "24:00" if b.end_time >= day_end else b.end_time.strftime("%H:%M"),
            "status": b.status,
            "makeup": b.needs_makeup_room,
        }
        for b in bookings
    ]
    return jsonify({"studio_id": studio_id, "date": target_date.isoformat(), "busy_slots": slots})
