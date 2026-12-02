import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_GROUP_ID = int(os.getenv("ADMIN_GROUP_ID") or 0)
COURIER_GROUP_ID = int(os.getenv("COURIER_GROUP_ID") or 0)
SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret")

# Bir nechta domen vergul bilan: https://a.netlify.app,https://parcel.uz
FRONTEND_URLS = [u.strip().rstrip("/") for u in os.getenv("FRONTEND_URL", "").split(",") if u.strip()]

_db = os.getenv("DATABASE_URL", "sqlite:///./parcel.db")
DATABASE_URL = _db.replace("postgres://", "postgresql+psycopg://", 1)
if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

# Render o'zi RENDER_EXTERNAL_URL beradi. Shu bo'lsa bot webhook rejimida ishlaydi
# (bepul tarifda server uxlab qolganda ham Telegram uni uyg'otadi). Lokalda esa polling.
PUBLIC_URL = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")
USE_POLLING = os.getenv("USE_POLLING", "").lower() in ("1", "true", "yes")

# SMS (Eskiz.uz)
ESKIZ_EMAIL = os.getenv("ESKIZ_EMAIL", "")
ESKIZ_PASSWORD = os.getenv("ESKIZ_PASSWORD", "")
ESKIZ_FROM = os.getenv("ESKIZ_FROM", "4546")
# Hamma buyurtmalar (bot orqali kelganlari ham) uchun doimiy SMS guruhi: "+998901234567,+998931112233"
SMS_DEFAULT_PHONES = [p.strip() for p in os.getenv("SMS_DEFAULT_PHONES", "").split(",") if p.strip()]
# Pul yo'qolib ketmasligi uchun: bir foydalanuvchi bir kunda ko'pi bilan shuncha SMS
SMS_DAILY_LIMIT = int(os.getenv("SMS_DAILY_LIMIT") or 100)
SMS_GROUP_MAX = int(os.getenv("SMS_GROUP_MAX") or 30)
