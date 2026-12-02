import hashlib, hmac, secrets, random, jwt
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from fastapi import FastAPI, Depends, HTTPException, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import or_, func, inspect, text
from sqlalchemy.orm import Session
from .config import SECRET_KEY, FRONTEND_URLS, SMS_DAILY_LIMIT, SMS_GROUP_MAX
from .database import Base, engine, get_db
from . import models as m, sms
from .bot import start_bot, stop_bot, notify_new_order, feed_update, WEBHOOK_PATH, WEBHOOK_SECRET

def migrate():
    """create_all mavjud jadvalga yangi ustun qo'shmaydi — shuning uchun qo'lda (mavjud ma'lumot saqlanadi)."""
    if "notify_group" not in {c["name"] for c in inspect(engine).get_columns("orders")}:
        default = "TRUE" if engine.dialect.name == "postgresql" else "1"
        with engine.begin() as c: c.execute(text(f"ALTER TABLE orders ADD COLUMN notify_group BOOLEAN DEFAULT {default}"))

@asynccontextmanager
async def lifespan(app):
    Base.metadata.create_all(engine); migrate(); await start_bot(); yield; await stop_bot()

app = FastAPI(title="Parcel", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=FRONTEND_URLS + ["http://localhost:5173"] if FRONTEND_URLS else ["*"], allow_methods=["*"], allow_headers=["*"])

# Yangi parollar tasodifiy "tuz" bilan; eski (tuzsiz) hashlar ham ishlaydi va birinchi kirishda avtomatik yangilanadi
def hp(p, salt=None):
    salt = salt or secrets.token_hex(8)
    return f"pbkdf2${salt}${hashlib.pbkdf2_hmac('sha256', p.encode(), salt.encode(), 100_000).hex()}"
def check_pw(stored, p):
    stored = stored or ""
    if stored.startswith("pbkdf2$"): return hmac.compare_digest(stored, hp(p, stored.split("$")[1]))
    return hmac.compare_digest(stored, hashlib.pbkdf2_hmac("sha256", p.encode(), b"parcel", 1000).hex())
def me(authorization: str = Header(None), db: Session = Depends(get_db)):
    try: u = db.get(m.User, int(jwt.decode((authorization or "").replace("Bearer ", ""), SECRET_KEY, ["HS256"])["sub"]))
    except Exception: u = None
    if not u: raise HTTPException(401, "Kirish talab qilinadi")
    return u
def key(x_api_key: str = Header(None)):
    if not hmac.compare_digest((x_api_key or "").encode(), SECRET_KEY.encode()): raise HTTPException(401, "Kalit noto'g'ri")
def uj(u): return {"id": u.id, "email": u.email, "name": u.name, "phone": u.phone, "address": u.address, "telegram_id": u.telegram_id}
def od(o):
    d = {c.name: getattr(o, c.name) for c in o.__table__.columns}
    d["courier"] = o.courier.name if o.courier else None
    d["events"] = [{"status": e.status, "note": e.note, "created_at": e.created_at} for e in o.events]
    return d

class Auth(BaseModel):
    email: str; password: str; name: str = ""
class OrderIn(BaseModel):
    from_address: str; to_address: str; phone: str; receiver_name: str = ""; notify_group: bool = True
class ProfileIn(BaseModel):
    name: str = ""; phone: str = ""; address: str = ""; telegram_id: str | None = None; password: str = ""
class SupportIn(BaseModel):
    name: str; email: str; message: str
class SmsContactIn(BaseModel):
    name: str = ""; phone: str
class SmsActiveIn(BaseModel):
    active: bool
class LocIn(BaseModel):
    tg_id: str; order_id: int; lat: float; lng: float

# Oddiy kirish: parol tekshiruvi yo'q (faqat mavjud foydalanuvchida parol mos kelishi kerak), yangi email bo'lsa avtomatik yaratiladi
@app.post("/api/auth/register")
@app.post("/api/auth/login")
def auth(a: Auth, db: Session = Depends(get_db)):
    email = a.email.strip().lower() or "guest"
    u = db.query(m.User).filter_by(email=email).first()
    if not u:
        u = m.User(email=email, password=hp(a.password), name=a.name or email.split("@")[0]); db.add(u); db.commit(); db.refresh(u)
    elif not check_pw(u.password, a.password): raise HTTPException(401, "Parol noto'g'ri")
    elif not u.password.startswith("pbkdf2$"): u.password = hp(a.password); db.commit()  # eski hashni yangilash
    return {"token": jwt.encode({"sub": str(u.id), "exp": datetime.utcnow() + timedelta(days=30)}, SECRET_KEY, "HS256"), "user": uj(u)}

@app.get("/api/profile")
def get_profile(u=Depends(me)): return uj(u)
@app.put("/api/profile")
def put_profile(p: ProfileIn, u=Depends(me), db: Session = Depends(get_db)):
    u.name, u.phone, u.address, u.telegram_id = p.name, p.phone, p.address, (p.telegram_id or None)
    if p.password: u.password = hp(p.password)
    db.commit(); return uj(u)

def mine(u, db):
    q = [m.Order.user_id == u.id] + ([m.Order.telegram_id == u.telegram_id] if u.telegram_id else [])
    return db.query(m.Order).filter(or_(*q)).order_by(m.Order.id.desc())

@app.post("/api/orders")
async def new_order(i: OrderIn, u=Depends(me), db: Session = Depends(get_db)):
    o = m.Order(tracking_number="PT" + str(random.randint(10**7, 10**8 - 1)), user_id=u.id, telegram_id=u.telegram_id, receiver_name=i.receiver_name or u.name,
                phone=i.phone, from_address=i.from_address, to_address=i.to_address, notify_group=i.notify_group, eta=datetime.utcnow() + timedelta(days=3))
    db.add(o); db.commit(); db.add(m.TrackingEvent(order_id=o.id, status="New Order")); db.commit(); db.refresh(o)
    await notify_new_order(o.id); db.refresh(o); return od(o)
@app.get("/api/orders")
def orders(u=Depends(me), db: Session = Depends(get_db)): return [od(o) for o in mine(u, db)]
@app.get("/api/orders/{oid}")
def order(oid: int, u=Depends(me), db: Session = Depends(get_db)):
    o = mine(u, db).filter(m.Order.id == oid).first()
    if not o: raise HTTPException(404, "Topilmadi")
    return od(o)

@app.get("/api/tracking/{tn}")
def tracking(tn: str, db: Session = Depends(get_db)):
    o = db.query(m.Order).filter_by(tracking_number=tn.strip().upper()).first()
    if not o: raise HTTPException(404, "Bunday posilka topilmadi")
    d = od(o)
    for k in ("phone", "telegram_id", "user_id", "receiver_name"): d.pop(k, None)
    l = db.query(m.CourierLocation).filter_by(order_id=o.id).order_by(m.CourierLocation.id.desc()).first()
    d["location"] = {"lat": l.lat, "lng": l.lng, "at": l.created_at} if l else None
    return d

@app.get("/api/stats")
def stats(db: Session = Depends(get_db)):
    return {"total": db.query(func.count(m.Order.id)).scalar(), "delivered": db.query(func.count(m.Order.id)).filter_by(status="Delivered").scalar()}

@app.get("/api/notifications")
def notifs(u=Depends(me), db: Session = Depends(get_db)):
    return db.query(m.Notification).filter_by(user_id=u.id).order_by(m.Notification.id.desc()).limit(100).all()
@app.put("/api/notifications/{nid}/read")
def read(nid: int, u=Depends(me), db: Session = Depends(get_db)):
    n = db.query(m.Notification).filter_by(id=nid, user_id=u.id).first()
    if n: n.read = True; db.commit()
    return {"ok": True}

@app.get("/api/analytics")
def analytics(u=Depends(me), db: Session = Depends(get_db)):
    os_ = mine(u, db).all(); by = {}
    for o in os_: by[o.status] = by.get(o.status, 0) + 1
    today = datetime.utcnow().date()
    week = [{"d": str(today - timedelta(days=i))[5:], "n": sum(1 for o in os_ if o.created_at.date() == today - timedelta(days=i))} for i in range(6, -1, -1)]
    months = sorted({o.created_at.strftime("%Y-%m") for o in os_})[-6:]
    return {"total": len(os_), "by_status": by, "delivered": by.get("Delivered", 0),
            "in_transit": sum(by.get(s, 0) for s in ("Picked Up", "In Transit", "Arrived at Destination", "Accepted")),
            "pending": sum(by.get(s, 0) for s in ("New Order", "Waiting for Courier", "Courier Assigned")),
            "week": week, "month": [{"d": mo, "n": sum(1 for o in os_ if o.created_at.strftime("%Y-%m") == mo)} for mo in months]}

@app.post("/api/support")
def support(s: SupportIn, u=Depends(me), db: Session = Depends(get_db)):
    r = m.SupportMessage(user_id=u.id, name=s.name, email=s.email, message=s.message); db.add(r); db.commit(); return {"ok": True}
@app.get("/api/support")
def support_list(u=Depends(me), db: Session = Depends(get_db)):
    return db.query(m.SupportMessage).filter_by(user_id=u.id).order_by(m.SupportMessage.id.desc()).all()

@app.post("/api/courier/location", dependencies=[Depends(key)])
def courier_loc(l: LocIn, db: Session = Depends(get_db)):
    c = db.query(m.Courier).filter_by(tg_id=l.tg_id).first()
    if not c: raise HTTPException(404, "Kuryer topilmadi")
    db.add(m.CourierLocation(courier_id=c.id, order_id=l.order_id, lat=l.lat, lng=l.lng)); db.commit(); return {"ok": True}
@app.get("/api/courier/orders", dependencies=[Depends(key)])
def courier_orders(tg_id: str, db: Session = Depends(get_db)):
    c = db.query(m.Courier).filter_by(tg_id=tg_id).first()
    return [od(o) for o in db.query(m.Order).filter_by(courier_id=c.id)] if c else []

# ---------- SMS guruh
def sg(g): return {"id": g.id, "name": g.name, "phone": g.phone, "active": g.active}
def sg_get(gid, u, db):
    g = db.query(m.SmsGroup).filter_by(id=gid, user_id=u.id).first()
    if not g: raise HTTPException(404, "Topilmadi")
    return g

@app.get("/api/sms/group")
def sms_group(u=Depends(me), db: Session = Depends(get_db)):
    return [sg(g) for g in db.query(m.SmsGroup).filter_by(user_id=u.id).order_by(m.SmsGroup.id)]
@app.post("/api/sms/group")
def sms_add(i: SmsContactIn, u=Depends(me), db: Session = Depends(get_db)):
    p = sms.norm_phone(i.phone)
    if not p: raise HTTPException(400, "Telefon raqam noto'g'ri (+998901234567)")
    if db.query(m.SmsGroup).filter_by(user_id=u.id, phone="+" + p).first(): raise HTTPException(409, "Bu raqam guruhda bor")
    if db.query(func.count(m.SmsGroup.id)).filter_by(user_id=u.id).scalar() >= SMS_GROUP_MAX: raise HTTPException(400, f"Guruhda {SMS_GROUP_MAX} tadan ko'p raqam bo'lmaydi")
    g = m.SmsGroup(user_id=u.id, name=i.name.strip()[:60], phone="+" + p); db.add(g); db.commit(); db.refresh(g); return sg(g)
@app.put("/api/sms/group/{gid}")
def sms_toggle(gid: int, i: SmsActiveIn, u=Depends(me), db: Session = Depends(get_db)):
    g = sg_get(gid, u, db); g.active = i.active; db.commit(); return sg(g)
@app.delete("/api/sms/group/{gid}")
def sms_del(gid: int, u=Depends(me), db: Session = Depends(get_db)):
    db.delete(sg_get(gid, u, db)); db.commit(); return {"ok": True}
@app.post("/api/sms/test")
def sms_test(u=Depends(me), db: Session = Depends(get_db)):
    if not sms.enabled(): raise HTTPException(503, "SMS hali sozlanmagan: serverda ESKIZ_EMAIL va ESKIZ_PASSWORD kiriting")
    phones = [g.phone for g in db.query(m.SmsGroup).filter_by(user_id=u.id, active=True)]
    if not phones: raise HTTPException(400, "Guruhda faol raqam yo'q")
    if sms.sent_today(db, u.id) + len(phones) > SMS_DAILY_LIMIT: raise HTTPException(429, "Kunlik SMS limiti tugagan")
    res = sms.send_group(phones, "Parcel: test SMS. Guruh sozlamalari ishlayapti.", u.id)
    ok = sum(1 for _, r in res if r["ok"]); bad = next((r["detail"] for _, r in res if not r["ok"]), "")
    return {"detail": f"{ok}/{len(res)} ta raqamga yuborildi" + (f". Xato: {bad}" if bad else "")}
@app.get("/api/sms/log")
def sms_log(u=Depends(me), db: Session = Depends(get_db)):
    return [{"id": l.id, "phone": l.phone, "message": l.message, "status": l.status, "created_at": l.created_at}
            for l in db.query(m.SmsLog).filter_by(user_id=u.id).order_by(m.SmsLog.id.desc()).limit(50)]

# ---------- Telegram webhook (Render'da polling o'rniga)
@app.post(WEBHOOK_PATH)
async def tg_webhook(request: Request, x_telegram_bot_api_secret_token: str = Header(None)):
    if not hmac.compare_digest((x_telegram_bot_api_secret_token or "").encode(), WEBHOOK_SECRET.encode()): raise HTTPException(403, "Ruxsat yo'q")
    await feed_update(await request.json()); return {"ok": True}


@app.api_route("/healthz", methods=["GET", "HEAD"])
def healthz(): return {"ok": True}
@app.get("/")
def root(): return {"app": "Parcel", "ok": True}
