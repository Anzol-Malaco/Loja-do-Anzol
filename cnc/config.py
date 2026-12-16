import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _database_url():
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        return "sqlite:///" + str(BASE_DIR / "instance" / "cnc.db")
    # Normaliza "postgres://" (não aceito pelo SQLAlchemy 2) e usa o driver psycopg 3.
    for prefixo in ("postgres://", "postgresql://"):
        if url.startswith(prefixo):
            return "postgresql+psycopg://" + url[len(prefixo):]
    return url


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY")
    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("FLASK_ENV") != "development"
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    MAX_CONTENT_LENGTH = 8 * 1024 * 1024
    PREFERRED_URL_SCHEME = "https"

    # Ao iniciar: importa produtos.xlsx se o catálogo estiver vazio e cria ADMIN_EMAIL/ADMIN_SENHA
    AUTO_PREPARAR = os.environ.get("AUTO_PREPARAR", "true").lower() != "false"

    # URL pública do site (usada no webhook do Mercado Pago e em e-mails)
    SITE_URL = os.environ.get("SITE_URL", "http://localhost:5000").rstrip("/")

    # Rate limit: em produção use Redis (Render Key Value) para valer entre workers
    RATELIMIT_STORAGE_URI = os.environ.get("REDIS_URL", "memory://")

    # E-mail (SMTP). Sem MAIL_SERVER, os e-mails são apenas registrados no log.
    MAIL_SERVER = os.environ.get("MAIL_SERVER")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", 587))
    MAIL_USE_SSL = os.environ.get("MAIL_USE_SSL", "false").lower() == "true"
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD")
    MAIL_FROM = os.environ.get("MAIL_FROM") or MAIL_USERNAME
    MAIL_LOJA = os.environ.get("MAIL_LOJA") or MAIL_FROM  # quem recebe avisos de pedido

    # Fotos em armazenamento compatível com S3 (Cloudflare R2, Backblaze B2...). Vazio = disco local.
    S3_BUCKET = os.environ.get("S3_BUCKET")
    S3_ENDPOINT = os.environ.get("S3_ENDPOINT")
    S3_REGION = os.environ.get("S3_REGION", "auto")
    S3_ACCESS_KEY = os.environ.get("S3_ACCESS_KEY")
    S3_SECRET_KEY = os.environ.get("S3_SECRET_KEY")
    S3_PUBLIC_URL = os.environ.get("S3_PUBLIC_URL")  # endereço público do bucket, sem / no fim

    # Mercado Pago
    MP_ACCESS_TOKEN = os.environ.get("MERCADO_PAGO_ACCESS_TOKEN")
    MP_WEBHOOK_SECRET = os.environ.get("MERCADO_PAGO_WEBHOOK_SECRET")

    # Melhor Envio (cotação Correios/transportadoras)
    MELHOR_ENVIO_TOKEN = os.environ.get("MELHOR_ENVIO_TOKEN")
    MELHOR_ENVIO_URL = os.environ.get("MELHOR_ENVIO_URL", "https://melhorenvio.com.br")
    MELHOR_ENVIO_CONTATO = os.environ.get("MELHOR_ENVIO_CONTATO", "")  # e-mail exigido no User-Agent


class DevConfig(Config):
    SECRET_KEY = Config.SECRET_KEY or "dev-apenas-local"
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = "teste"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    AUTO_PREPARAR = False
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    SESSION_COOKIE_SECURE = False
    MP_ACCESS_TOKEN = None
    MELHOR_ENVIO_TOKEN = None
    S3_BUCKET = None
    MAIL_SERVER = None
