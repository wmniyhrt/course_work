"""Скрипт заполнения БД тестовыми данными (не менее 5000 записей в основной таблице bookings)."""
import random
import argparse
from datetime import datetime, timedelta
from decimal import Decimal

from app import create_app, db
from app.models import AuditLog, Booking, Equipment, Studio, User
from app.security import encrypt_value


def seed(reset=False):
    random.seed(42)
    app = create_app()
    with app.app_context():
        if User.query.first() or Booking.query.first():
            if not reset:
                print("База уже содержит данные. Для явного сброса используйте --reset.")
                return
            db.drop_all()
            db.create_all()

        # 1. Пользователи (админ, сотрудник, клиенты)
        admin = User(username="admin", email="admin@photostudio.local", full_name="Одиноков Александр (Админ)", role="admin")
        admin.set_password("AdminPass123!")
        admin.phone = "+7 (900) 111-22-33"
        admin.passport = "4510 123456"

        staff = User(username="staff", email="staff@photostudio.local", full_name="Смирнова Анна (Сотрудник)", role="staff")
        staff.set_password("StaffPass123!")
        staff.phone = "+7 (900) 444-55-66"

        client = User(username="client", email="client@photostudio.local", full_name="Иванов Иван (Клиент)", role="client")
        client.set_password("ClientPass123!")
        client.phone = "+7 (900) 777-88-99"
        client.passport = "4511 654321"

        db.session.add_all([admin, staff, client])
        db.session.flush()

        # Доп. клиенты
        extra_clients = []
        for i in range(1, 51):
            u = User(
                username=f"client_{i}",
                email=f"client_{i}@example.com",
                full_name=f"Тестовый Клиент {i}",
                role="client",
                password_hash=client.password_hash,
                phone_encrypted=encrypt_value(f"+7 (915) 000-{i:04d}"),
            )
            extra_clients.append(u)
        db.session.add_all(extra_clients)
        db.session.flush()
        all_client_ids = [client.id] + [u.id for u in extra_clients]

        # 2. Залы фотостудии
        studios_data = [
            ("Зал «Лофт»", "Просторный индустриальный зал с кирпичной стеной и панорамными окнами.", 2500, 85, 12, True),
            ("Зал «Циклорама»", "Белоснежная угловая циклорама 6x6м для каталожных и fashion-съемок.", 3000, 70, 10, True),
            ("Зал «Минимал»", "Светлый скандинавский интерьер с естественным светом и мебелью.", 2000, 50, 6, True),
            ("Зал «Неон»", "Темный зал с RGB-трубками и дым-машиной для креативных клипов.", 2800, 60, 8, False),
            ("Зал «Классика»", "Интерьер с лепниной, камином и винтажным паркетом.", 3200, 90, 15, True),
            ("Зал «Предметный»", "Компактная студия с предметным столом и макро-светом.", 1500, 30, 4, False),
        ]
        studios = []
        for name, desc, rate, area, cap, makeup in studios_data:
            s = Studio(name=name, description=desc, hourly_rate=Decimal(rate), area_sqm=area, capacity=cap, has_makeup_room=makeup)
            studios.append(s)
        db.session.add_all(studios)
        db.session.flush()

        # 3. Оборудование
        equip_data = [
            ("Profoto D2 1000 AirTTL", "Импульсный свет", 600, 6),
            ("Aputure 600d Pro", "Постоянный свет", 750, 4),
            ("Godox AD600Pro", "Импульсный свет", 450, 8),
            ("Октобокс Profoto 150см", "Модификаторы", 250, 5),
            ("Стрипбокс 30x120см", "Модификаторы", 200, 6),
            ("Дым-машина Antari", "Спецэффекты", 400, 2),
            ("Штатив Manfrotto 055", "Стойки и штативы", 150, 10),
            ("Синхронизатор Profoto Connect", "Аксессуары", 200, 6),
        ]
        for name, cat, rate, qty in equip_data:
            db.session.add(Equipment(name=name, category=cat, hourly_rate=Decimal(rate), quantity_total=qty))

        # 4. Массовая генерация >= 5200 записей в основной таблице bookings
        base_date = datetime(2025, 1, 1, 9, 0, 0)
        statuses = ["completed", "confirmed", "pending", "cancelled"]
        bookings_payload = []

        # Генерируем 5200 непересекающихся записей по залам на разные дни/часы
        for i in range(5200):
            studio = studios[i % len(studios)]
            day_offset = (i // len(studios)) // 4
            slot_in_day = (i // len(studios)) % 4
            start_dt = base_date + timedelta(days=day_offset, hours=slot_in_day * 3)
            duration = random.choice([1, 2, 3])
            end_dt = start_dt + timedelta(hours=duration)
            needs_makeup = studio.has_makeup_room and (i % 3 == 0)
            price = float(studio.hourly_rate) * duration + (500.0 if needs_makeup else 0.0)

            bookings_payload.append({
                "user_id": random.choice(all_client_ids),
                "studio_id": studio.id,
                "start_time": start_dt,
                "end_time": end_dt,
                "needs_makeup_room": needs_makeup,
                "status": statuses[i % len(statuses)],
                "total_price": Decimal(str(price)),
                "notes": f"Тестовая съемка #{i + 1}",
                "created_at": start_dt - timedelta(days=2),
            })

        db.session.bulk_insert_mappings(Booking, bookings_payload)

        # 5. Начальные записи аудита
        db.session.add(AuditLog(
            user_id=admin.id,
            event_type="SYSTEM_SEEDED",
            ip_address="127.0.0.1",
            user_agent="seed_db.py",
            details="База данных успешно инициализирована: 5200 бронирований.",
            severity="INFO",
        ))
        db.session.commit()
        print("Готово! Создано записей в таблице bookings:", Booking.query.count())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="Удалить все текущие данные и заполнить демонстрационными")
    seed(parser.parse_args().reset)
