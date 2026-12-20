from datetime import datetime, timedelta
from flask import Blueprint, jsonify, render_template, request
from app.models import Booking, Equipment, Studio

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def index():
    search_q = request.args.get("q", "").strip()
    makeup_only = request.args.get("makeup", "") == "1"

    query = Studio.query.filter_by(is_active=True)
    if search_q:
        query = query.filter(Studio.name.ilike(f"%{search_q}%"))
    if makeup_only:
        query = query.filter_by(has_makeup_room=True)

    studios = query.order_by(Studio.id.asc()).all()
    equipment_list = Equipment.query.filter_by(is_active=True).order_by(Equipment.category, Equipment.name).all()
    total_bookings_count = Booking.query.count()

    return render_template(
        "index.html",
        studios=studios,
        equipment_list=equipment_list,
        total_bookings_count=total_bookings_count,
        search_q=search_q,
        makeup_only=makeup_only,
    )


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
