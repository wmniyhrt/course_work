from datetime import datetime, timezone
from flask_login import UserMixin
from app import db, bcrypt
from app.security import encrypt_value, decrypt_value


def utcnow_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


STUDIO_IMAGE_MAP = {
    "лофт": "studio_loft.jpg",
    "циклорама": "studio_cyclorama.jpg",
    "минимал": "studio_minimal.jpg",
    "неон": "studio_neon.jpg",
    "классика": "studio_classic.jpg",
    "предметн": "studio_product.jpg",
}


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="client")  # guest, client, staff, admin
    password_hash = db.Column(db.String(128), nullable=False)

    # Конфиденциальные персональные данные хранятся в зашифрованном виде (Fernet)
    phone_encrypted = db.Column(db.Text, nullable=True)
    passport_encrypted = db.Column(db.Text, nullable=True)

    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow_naive, nullable=False)

    bookings = db.relationship("Booking", backref="client", lazy="dynamic")
    sessions = db.relationship("UserSession", backref="user", lazy="dynamic")
    audit_logs = db.relationship("AuditLog", backref="user", lazy="dynamic")
    favorites = db.relationship("FavoriteStudio", backref="user", lazy="dynamic", cascade="all, delete-orphan")
    reviews = db.relationship("Review", backref="author", lazy="dynamic", cascade="all, delete-orphan")
    notifications = db.relationship("Notification", backref="user", lazy="dynamic", cascade="all, delete-orphan")

    def set_password(self, raw_password: str):
        self.password_hash = bcrypt.generate_password_hash(raw_password).decode("utf-8")

    def check_password(self, raw_password: str) -> bool:
        return bcrypt.check_password_hash(self.password_hash, raw_password)

    @property
    def phone(self) -> str | None:
        return decrypt_value(self.phone_encrypted)

    @phone.setter
    def phone(self, value: str | None):
        self.phone_encrypted = encrypt_value(value)

    @property
    def passport(self) -> str | None:
        return decrypt_value(self.passport_encrypted)

    @passport.setter
    def passport(self, value: str | None):
        self.passport_encrypted = encrypt_value(value)


class Studio(db.Model):
    __tablename__ = "studios"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    description = db.Column(db.Text, nullable=False)
    hourly_rate = db.Column(db.Numeric(10, 2), nullable=False)
    area_sqm = db.Column(db.Integer, nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    has_makeup_room = db.Column(db.Boolean, default=True, nullable=False)
    makeup_room_fee = db.Column(db.Numeric(10, 2), default=500, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    bookings = db.relationship("Booking", backref="studio", lazy="dynamic")
    reviews = db.relationship("Review", backref="studio", lazy="dynamic", cascade="all, delete-orphan")
    favorited_by = db.relationship("FavoriteStudio", backref="studio", lazy="dynamic", cascade="all, delete-orphan")

    @property
    def image_filename(self) -> str:
        name_low = (self.name or "").lower()
        for key, filename in STUDIO_IMAGE_MAP.items():
            if key in name_low:
                return filename
        return "hero.jpg"

    @property
    def avg_rating(self) -> float:
        ratings = [r.rating for r in self.reviews.all()]
        return round(sum(ratings) / len(ratings), 1) if ratings else 0.0

    @property
    def reviews_count(self) -> int:
        return self.reviews.count()


class Equipment(db.Model):
    __tablename__ = "equipment"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    category = db.Column(db.String(60), nullable=False)
    hourly_rate = db.Column(db.Numeric(10, 2), nullable=False)
    quantity_total = db.Column(db.Integer, nullable=False, default=1)
    is_active = db.Column(db.Boolean, default=True, nullable=False)


class Booking(db.Model):
    __tablename__ = "bookings"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    studio_id = db.Column(db.Integer, db.ForeignKey("studios.id"), nullable=False, index=True)
    start_time = db.Column(db.DateTime, nullable=False, index=True)
    end_time = db.Column(db.DateTime, nullable=False, index=True)
    needs_makeup_room = db.Column(db.Boolean, default=False, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)  # pending, confirmed, completed, cancelled
    total_price = db.Column(db.Numeric(10, 2), nullable=False)
    notes = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow_naive, nullable=False)

    equipment_items = db.relationship("BookingEquipment", backref="booking", cascade="all, delete-orphan")


class BookingEquipment(db.Model):
    __tablename__ = "booking_equipment"

    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("bookings.id"), nullable=False, index=True)
    equipment_id = db.Column(db.Integer, db.ForeignKey("equipment.id"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)

    equipment = db.relationship("Equipment")


class UserSession(db.Model):
    __tablename__ = "user_sessions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    session_token_hash = db.Column(db.String(64), unique=True, nullable=False, index=True)
    ip_address = db.Column(db.String(45), nullable=False)
    user_agent = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow_naive, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    is_revoked = db.Column(db.Boolean, default=False, nullable=False)


class AuditLog(db.Model):
    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    event_type = db.Column(db.String(64), nullable=False, index=True)
    ip_address = db.Column(db.String(45), nullable=False)
    user_agent = db.Column(db.String(255), nullable=True)
    details = db.Column(db.Text, nullable=False)
    severity = db.Column(db.String(16), nullable=False, default="INFO")  # INFO, WARNING, CRITICAL
    created_at = db.Column(db.DateTime, default=utcnow_naive, nullable=False, index=True)


class FavoriteStudio(db.Model):
    __tablename__ = "favorite_studios"
    __table_args__ = (db.UniqueConstraint("user_id", "studio_id", name="uq_user_studio_fav"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    studio_id = db.Column(db.Integer, db.ForeignKey("studios.id"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow_naive, nullable=False)


class Review(db.Model):
    __tablename__ = "reviews"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    studio_id = db.Column(db.Integer, db.ForeignKey("studios.id"), nullable=False, index=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("bookings.id"), nullable=True, index=True)
    rating = db.Column(db.Integer, nullable=False)  # 1..5
    comment = db.Column(db.String(500), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow_naive, nullable=False)


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    message = db.Column(db.String(400), nullable=False)
    category = db.Column(db.String(20), nullable=False, default="info")  # info, success, warning, danger
    is_read = db.Column(db.Boolean, default=False, nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow_naive, nullable=False)


class FeedbackMessage(db.Model):
    __tablename__ = "feedback_messages"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    subject = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="new")  # new, read, resolved
    created_at = db.Column(db.DateTime, default=utcnow_naive, nullable=False)


class LoginAttempt(db.Model):
    __tablename__ = "login_attempts"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), nullable=False, index=True)
    ip_address = db.Column(db.String(45), nullable=False, index=True)
    success = db.Column(db.Boolean, default=False, nullable=False)
    attempted_at = db.Column(db.DateTime, default=utcnow_naive, nullable=False, index=True)
