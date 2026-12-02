"""Eskiz.uz orqali SMS. Barcha xatolar ichkarida ushlanadi — SMS ishlamasa ham buyurtma oqimi to'xtamaydi."""
import re
import time
import logging
import threading
from datetime import datetime, timedelta
import requests
from sqlalchemy import func
from . import models as m
from .config import ESKIZ_EMAIL, ESKIZ_PASSWORD, ESKIZ_FROM, SMS_DEFAULT_PHONES, SMS_DAILY_LIMIT
from .database import SessionLocal

log = logging.getLogger("sms")
BASE = "https://notify.eskiz.uz/api"
_tok = {"v": None, "t": 0.0}
_lock = threading.Lock()

# "Waiting for Courier" yuborilmaydi: buyurtma yaratilgan zahoti keladi, ikkinchi SMS ortiqcha bo'lardi
LABELS = {
    "New Order": "buyurtma qabul qilindi",
    "Courier Assigned": "kuryer tayinlandi",
    "Accepted": "kuryer buyurtmani qabul qildi",
    "Picked Up": "olib ketildi",
    "In Transit": "yo'lda",
    "Arrived at Destination": "manzilga yetib keldi",
    "Delivered": "yetkazildi",
    "Cancelled": "bekor qilindi",
    "Delivery Failed": "yetkazib bo'lmadi",
}


def enabled() -> bool:
    return bool(ESKIZ_EMAIL and ESKIZ_PASSWORD)


def norm_phone(p):
    """'+998 90 123-45-67' -> '998901234567'; noto'g'ri bo'lsa None."""
    d = re.sub(r"\D", "", p or "")
    if len(d) == 9:
        d = "998" + d
    return d if re.fullmatch(r"998\d{9}", d) else None


def _token(force=False):
    with _lock:
        # Eskiz tokeni ~30 kun amal qiladi
        if force or not _tok["v"] or time.time() - _tok["t"] > 20 * 86400:
            r = requests.post(f"{BASE}/auth/login", data={"email": ESKIZ_EMAIL, "password": ESKIZ_PASSWORD}, timeout=15)
            r.raise_for_status()
            _tok.update(v=r.json()["data"]["token"], t=time.time())
        return _tok["v"]


def send_sms(phone, text):
    """Bitta raqamga. {'ok': bool, 'detail': str} qaytaradi, hech qachon xato ko'tarmaydi."""
    p = norm_phone(phone)
    if not p:
        return {"ok": False, "detail": "raqam noto'g'ri"}
    if not enabled():
        return {"ok": False, "detail": "SMS sozlanmagan (ESKIZ_EMAIL / ESKIZ_PASSWORD)"}
    try:
        r = None
        for attempt in (1, 2):  # token eskirgan bo'lsa bir marta yangilab qayta urinadi
            r = requests.post(f"{BASE}/message/sms/send", headers={"Authorization": f"Bearer {_token(force=attempt == 2)}"},
                              data={"mobile_phone": p, "message": text, "from": ESKIZ_FROM}, timeout=15)
            if r.status_code != 401:
                break
        ok = r.status_code == 200
        return {"ok": ok, "detail": "yuborildi" if ok else r.text[:200]}
    except Exception as e:
        log.warning("SMS xatosi: %s", e)
        return {"ok": False, "detail": str(e)[:200]}


def _save(user_id, phone, text, res):
    db = SessionLocal()
    try:
        db.add(m.SmsLog(user_id=user_id, phone="+" + (norm_phone(phone) or str(phone)), message=text, status="sent" if res["ok"] else "failed"))
        db.commit()
    except Exception as e:
        log.warning("SMS log xatosi: %s", e)
    finally:
        db.close()


def send_group(phones, text, user_id=None):
    """Bir xil matnni guruhga yuboradi (takroriy raqamlar bir martadan). [(raqam, natija)] qaytaradi."""
    seen, out = set(), []
    for ph in phones:
        n = norm_phone(ph)
        if not n or n in seen:
            continue
        seen.add(n)
        res = send_sms(n, text)
        _save(user_id, n, text, res)
        out.append((n, res))
    return out


def sent_today(db, user_id):
    since = datetime.utcnow() - timedelta(days=1)
    q = db.query(func.count(m.SmsLog.id)).filter(m.SmsLog.created_at >= since)
    q = q.filter(m.SmsLog.user_id == user_id) if user_id else q.filter(m.SmsLog.user_id.is_(None))
    return q.scalar() or 0


def notify_order(db, o, status):
    """Holat o'zgarganda chaqiriladi: qabul qiluvchi + buyurtma egasi + SMS guruhi. Alohida oqimda yuboradi."""
    if not enabled() or status not in LABELS:
        return
    phones = [o.phone]
    uid = o.user_id
    if uid:
        owner = db.get(m.User, uid)
        if owner and owner.phone:
            phones.append(owner.phone)
        if o.notify_group is not False:
            phones += [g.phone for g in db.query(m.SmsGroup).filter_by(user_id=uid, active=True)]
    phones += SMS_DEFAULT_PHONES
    if sent_today(db, uid) >= SMS_DAILY_LIMIT:
        log.warning("SMS kunlik limiti tugadi (user_id=%s)", uid)
        return
    text = f"Parcel: {o.tracking_number} - {LABELS[status]}."
    threading.Thread(target=send_group, args=(phones, text, uid), daemon=True).start()
