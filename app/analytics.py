"""Агрегированная аналитическая выгрузка без идентификаторов клиентов и ПДн."""
import csv
import io
from collections import defaultdict
from decimal import Decimal
from app.models import Booking, Studio

STATUS_LABELS = {'pending': 'Ожидает', 'confirmed': 'Подтверждено', 'completed': 'Завершено', 'cancelled': 'Отменено'}


def bookings_csv():
    grouped = defaultdict(lambda: [0, Decimal(0), Decimal(0), Decimal(0), 0])
    for b, studio_name in Booking.query.join(Studio, Booking.studio_id == Studio.id).with_entities(Booking, Studio.name).yield_per(500):
        key = (b.start_time.date().isoformat(), studio_name, STATUS_LABELS.get(b.status, b.status))
        row = grouped[key]
        row[0] += 1
        row[1] += Decimal(str((b.end_time - b.start_time).total_seconds())) / Decimal(3600)
        row[2] += b.total_price
        if b.status == 'completed':
            row[3] += b.total_price
        row[4] += int(b.needs_makeup_room)
    out = io.StringIO(newline='')
    writer = csv.writer(out, delimiter=';')
    writer.writerow(['booking_date', 'studio', 'status', 'bookings_count', 'booked_hours', 'booking_amount_rub', 'completed_amount_rub', 'makeup_count'])
    for key, row in sorted(grouped.items()):
        writer.writerow([*key, row[0], f'{row[1]:.2f}', f'{row[2]:.2f}', f'{row[3]:.2f}', row[4]])
    return out.getvalue().encode('utf-8-sig')
