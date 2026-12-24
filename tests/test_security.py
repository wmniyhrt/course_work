from datetime import datetime, timedelta
import pytest

from app import create_app, db
from app.models import AuditLog, Studio, User
from config import Config


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    WTF_CSRF_ENABLED = True
    SECRET_KEY = "test-secret-key-for-unit-tests-only"


@pytest.fixture
def client():
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        u1 = User(username="alice", email="alice@test.ru", full_name="Alice", role="client")
        u1.set_password("StrongPass123!")
        u1.phone = "+79990001122"

        u2 = User(username="bob", email="bob@test.ru", full_name="Bob", role="client")
        u2.set_password("StrongPass123!")

        studio = Studio(name="Test Hall", description="Desc", hourly_rate=2000, area_sqm=50, capacity=5, has_makeup_room=True)
        db.session.add_all([u1, u2, studio])
        db.session.commit()
    with app.test_client() as test_client:
        yield test_client


def test_pii_encryption_in_db(client):
    """Проверка: в БД хранится шифротекст, а не открытый номер телефона."""
    with client.application.app_context():
        u = User.query.filter_by(username="alice").first()
        assert u.phone == "+79990001122"
        assert u.phone_encrypted != "+79990001122"
        assert u.phone_encrypted.startswith("gAAAAA")


def test_rbac_blocks_client_from_admin(client):
    """Проверка: клиент получает 403 при попытке открыть /admin и событие логируется."""
    # Отключаем CSRF только для упрощенного теста логина или берем токен
    client.application.config["WTF_CSRF_ENABLED"] = False
    client.post("/auth/login", data={"username": "alice", "password": "StrongPass123!"})
    resp = client.get("/admin")
    assert resp.status_code == 403
    with client.application.app_context():
        log = AuditLog.query.filter_by(event_type="UNAUTHORIZED_ACCESS_ATTEMPT").first()
        assert log is not None


def test_double_booking_prevented(client):
    """Проверка: второе бронирование на то же время отклоняется с кодом 409."""
    client.application.config["WTF_CSRF_ENABLED"] = False
    target_date = (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%d")

    client.post("/auth/login", data={"username": "alice", "password": "StrongPass123!"})
    r1 = client.post("/studios/1", data={
        "booking_date": target_date,
        "start_hour": "12",
        "duration_hours": "2",
        "needs_makeup_room": "y",
        "equipment_id": "0",
        "equipment_qty": "1",
    })
    assert r1.status_code in (200, 302)

    r2 = client.post("/studios/1", data={
        "booking_date": target_date,
        "start_hour": "13",
        "duration_hours": "2",
        "equipment_id": "0",
        "equipment_qty": "1",
    })
    assert r2.status_code == 409


def test_xss_blocked_and_logged(client):
    """Проверка: XSS-нагрузка в комментарии блокируется с кодом 400."""
    client.application.config["WTF_CSRF_ENABLED"] = False
    target_date = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
    client.post("/auth/login", data={"username": "alice", "password": "StrongPass123!"})
    resp = client.post("/studios/1", data={
        "booking_date": target_date,
        "start_hour": "10",
        "duration_hours": "1",
        "equipment_id": "0",
        "equipment_qty": "1",
        "notes": "<script>alert('XSS')</script>",
    })
    assert resp.status_code == 400


def test_expired_session_rejected(client):
    from app.models import UserSession, utcnow_naive
    client.application.config['WTF_CSRF_ENABLED'] = False
    client.post('/auth/login', data={'username': 'alice', 'password': 'StrongPass123!'})
    with client.application.app_context():
        sess = UserSession.query.one()
        sess.expires_at = utcnow_naive() - timedelta(seconds=1)
        db.session.commit()
    assert client.get('/profile').status_code == 302


def test_missing_session_rejected(client):
    client.application.config['WTF_CSRF_ENABLED'] = False
    client.post('/auth/login', data={'username': 'alice', 'password': 'StrongPass123!'})
    with client.session_transaction() as session:
        session.pop('sid')
    assert client.get('/profile').status_code == 302


def test_external_redirect_blocked(client):
    client.application.config['WTF_CSRF_ENABLED'] = False
    resp = client.post('/auth/login?next=https://example.com', data={'username': 'alice', 'password': 'StrongPass123!'})
    assert resp.location == '/'


def test_analytics_access_and_no_pii(client):
    from app.models import Booking
    client.application.config['WTF_CSRF_ENABLED'] = False
    client.post('/auth/login', data={'username': 'alice', 'password': 'StrongPass123!'})
    assert client.get('/admin/analytics/export').status_code == 403
    with client.application.app_context():
        u = User.query.filter_by(username='alice').one()
        u.role = 'admin'
        start = datetime.now() + timedelta(days=1)
        db.session.add(Booking(user_id=u.id, studio_id=1, start_time=start, end_time=start+timedelta(hours=2), total_price=4000, status='completed'))
        db.session.commit()
    resp = client.get('/admin/analytics/export')
    assert resp.status_code == 200
    import csv, io
    rows = list(csv.DictReader(io.StringIO(resp.data.decode('utf-8-sig')), delimiter=';'))
    assert rows[0]['bookings_count'] == '1'
    assert rows[0]['completed_amount_rub'] == '4000.00'
    assert 'alice' not in resp.data.decode('utf-8-sig')
    assert 'user_id' not in rows[0]


def test_cancelled_booking_cannot_be_restored(client):
    from app.models import Booking
    client.application.config['WTF_CSRF_ENABLED'] = False
    with client.application.app_context():
        u = User.query.filter_by(username='alice').one()
        u.role = 'staff'
        start = datetime.now() + timedelta(days=1)
        db.session.add(Booking(user_id=u.id, studio_id=1, start_time=start, end_time=start+timedelta(hours=2), total_price=4000, status='cancelled'))
        db.session.commit()
    client.post('/auth/login', data={'username':'alice','password':'StrongPass123!'})
    client.post('/staff/bookings/1/status', data={'status':'confirmed'})
    with client.application.app_context():
        assert db.session.get(Booking, 1).status == 'cancelled'


def test_csrf_required(client):
    assert client.post('/auth/login', data={'username':'alice','password':'StrongPass123!'}).status_code == 400


def test_invalid_schedule(client):
    assert client.get('/api/studios/999/schedule').status_code == 404
    assert client.get('/api/studios/1/schedule?date=invalid').status_code == 400


def test_login_rate_limit_blocks_bruteforce(client):
    """Проверка: после 5 неудачных попыток входа возвращается HTTP 429."""
    client.application.config["WTF_CSRF_ENABLED"] = False
    for _ in range(5):
        resp = client.post("/auth/login", data={"username": "alice", "password": "WrongPassword!"})
        assert resp.status_code == 401
    blocked = client.post("/auth/login", data={"username": "alice", "password": "StrongPass123!"})
    assert blocked.status_code == 429
    with client.application.app_context():
        log = AuditLog.query.filter_by(event_type="RATE_LIMIT_LOCKOUT").first()
        assert log is not None


def test_security_headers_present(client):
    """Проверка: заголовки безопасности добавляются ко всем ответам."""
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"


def test_catalog_filters_and_info_pages(client):
    """Проверка: фильтрация каталога и новые информационные страницы."""
    assert client.get("/?q=Test&min_price=1000&max_price=3000&min_area=30&min_capacity=2&makeup=1&sort=price_asc").status_code == 200
    for path in ("/services", "/faq", "/rules", "/contacts"):
        assert client.get(path).status_code == 200


def test_favorite_studio_toggle(client):
    """Проверка: добавление и удаление студии из избранного."""
    from app.models import FavoriteStudio
    client.application.config["WTF_CSRF_ENABLED"] = False
    client.post("/auth/login", data={"username": "alice", "password": "StrongPass123!"})
    client.post("/studios/1/favorite")
    with client.application.app_context():
        assert FavoriteStudio.query.count() == 1
    client.post("/studios/1/favorite")
    with client.application.app_context():
        assert FavoriteStudio.query.count() == 0


def test_working_hours_validation(client):
    """Проверка: нельзя забронировать время позже 23:00."""
    from app.models import Booking
    client.application.config["WTF_CSRF_ENABLED"] = False
    client.post("/auth/login", data={"username": "alice", "password": "StrongPass123!"})
    target_date = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")
    client.post("/studios/1", data={
        "booking_date": target_date,
        "start_hour": "20",
        "duration_hours": "5",
        "equipment_id": "0",
        "equipment_qty": "1",
    })
    with client.application.app_context():
        assert Booking.query.count() == 0


def test_contacts_feedback_xss_blocked(client):
    """Проверка: XSS в форме обратной связи отклоняется с кодом 400."""
    client.application.config["WTF_CSRF_ENABLED"] = False
    resp = client.post("/contacts", data={
        "name": "Tester",
        "email": "tester@example.com",
        "subject": "Question",
        "message": "<script>alert(1)</script> test message",
    })
    assert resp.status_code == 400
