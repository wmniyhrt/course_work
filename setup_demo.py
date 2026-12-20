"""Подготовка локальной демонстрации без общих секретов."""
from pathlib import Path
import secrets
from cryptography.fernet import Fernet

root = Path(__file__).resolve().parent
config = root / '.env'
if not config.exists():
    if (root / 'instance' / 'photostudio_local.db').exists():
        raise SystemExit('Обнаружена существующая БД без .env. Восстановите исходный .env, чтобы не потерять доступ к зашифрованным данным.')
    config.write_text('SECRET_KEY=' + secrets.token_hex(32) + '\nFERNET_KEY=' + Fernet.generate_key().decode() + '\nDATABASE_URL=sqlite:///photostudio_local.db\nSESSION_COOKIE_SECURE=False\n', encoding='utf-8')
from seed_db import seed
seed()
