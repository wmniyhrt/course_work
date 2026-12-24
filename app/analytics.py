"""Агрегированная аналитическая выгрузка без ПДн и расчёт данных для графиков Chart.js."""
import csv
import io
from collections import defaultdict
from decimal import Decimal

from app.models import Booking, BookingEquipment, Equipment, Studio

STATUS_LABELS = {
    "pending": "Ожидает",
    "confirmed": "Подтверждено",
    "completed": "Завершено",
    "cancelled": "Отменено",
}


def bookings_csv():
    """Экспорт CSV для Yandex DataLens без идентификаторов клиентов и ПДн."""
    grouped = defaultdict(lambda: [0, Decimal(0), Decimal(0), Decimal(0), 0])
    for b, studio_name in (
        Booking.query.join(Studio, Booking.studio_id == Studio.id)
        .with_entities(Booking, Studio.name)
        .yield_per(500)
    ):
        key = (b.start_time.date().isoformat(), studio_name, STATUS_LABELS.get(b.status, b.status))
        row = grouped[key]
        row[0] += 1
        row[1] += Decimal(str((b.end_time - b.start_time).total_seconds())) / Decimal(3600)
        row[2] += b.total_price
        if b.status == "completed":
            row[3] += b.total_price
        row[4] += int(b.needs_makeup_room)

    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=";")
    writer.writerow(
        [
            "booking_date",
            "studio",
            "status",
            "bookings_count",
            "booked_hours",
            "booking_amount_rub",
            "completed_amount_rub",
            "makeup_count",
        ]
    )
    for key, row in sorted(grouped.items()):
        writer.writerow([*key, row[0], f"{row[1]:.2f}", f"{row[2]:.2f}", f"{row[3]:.2f}", row[4]])
    return out.getvalue().encode("utf-8-sig")


def dashboard_analytics():
    """Реальные агрегированные показатели из БД для интерактивных графиков Chart.js."""
    monthly_counts = defaultdict(int)
    monthly_revenue = defaultdict(float)
    status_counts = defaultdict(int)
    studio_counts = defaultdict(int)
    studio_revenue = defaultdict(float)
    total_revenue = 0.0

    rows = (
        Booking.query.join(Studio, Booking.studio_id == Studio.id)
        .with_entities(Booking.start_time, Booking.status, Booking.total_price, Studio.name)
        .all()
    )

    for start_time, status, total_price, studio_name in rows:
        ym = start_time.strftime("%Y-%m")
        price_f = float(total_price or 0)
        monthly_counts[ym] += 1
        status_counts[STATUS_LABELS.get(status, status)] += 1
        studio_counts[studio_name] += 1
        if status == "completed":
            monthly_revenue[ym] += price_f
            studio_revenue[studio_name] += price_f
            total_revenue += price_f

    months_sorted = sorted(monthly_counts.keys())[-12:]
    eq_counts = defaultdict(int)
    for qty, eq_name in (
        BookingEquipment.query.join(Equipment, BookingEquipment.equipment_id == Equipment.id)
        .with_entities(BookingEquipment.quantity, Equipment.name)
        .all()
    ):
        eq_counts[eq_name] += int(qty or 0)

    eq_sorted = sorted(eq_counts.items(), key=lambda x: x[1], reverse=True)[:8]
    studio_sorted = sorted(studio_counts.items(), key=lambda x: x[1], reverse=True)

    return {
        "total_revenue": round(total_revenue, 2),
        "total_bookings": len(rows),
        "months": months_sorted,
        "monthly_bookings": [monthly_counts[m] for m in months_sorted],
        "monthly_revenue": [round(monthly_revenue[m], 2) for m in months_sorted],
        "status_labels": list(status_counts.keys()),
        "status_values": list(status_counts.values()),
        "studio_labels": [s[0] for s in studio_sorted],
        "studio_counts": [s[1] for s in studio_sorted],
        "studio_revenue": [round(studio_revenue[s[0]], 2) for s in studio_sorted],
        "equipment_labels": [e[0] for e in eq_sorted],
        "equipment_values": [e[1] for e in eq_sorted],
    }
