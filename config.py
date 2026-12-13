import os
from datetime import timedelta
from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-fallback-secret-key-change-in-env")
    FERNET_KEY = os.getenv("FERNET_KEY", "")

    # Основная БД — PostgreSQL через psycopg2
    SQLALCHEMY_DATABASE_URI = os.getenv(
        "DATABASE_URL",
        "sqlite:///photostudio_local.db",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Безопасность cookies и сессий
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "False").lower() == "true"
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    PERMANENT_SESSION_LIFETIME = timedelta(hours=4)

    # Включённая CSRF-защита для всех форм
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600
