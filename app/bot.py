import asyncio, random, logging, hashlib
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (CallbackQuery, Message, ReplyKeyboardMarkup, KeyboardButton, Update)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from .config import BOT_TOKEN, ADMIN_GROUP_ID, COURIER_GROUP_ID, PUBLIC_URL, USE_POLLING, SECRET_KEY
from .database import SessionLocal
from . import models as m, sms

bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
dp = Dispatcher(storage=MemoryStorage())
dp.message.filter(F.chat.type == "private")
ICON = {"New Order": "🆕", "Waiting for Courier": "⏳", "Courier Assigned": "👤", "Accepted": "✅", "Picked Up": "📦", "In Transit": "🚚",
        "Arrived at Destination": "📍", "Delivered": "🎉", "Cancelled": "❌", "Delivery Failed": "⚠️"}
CODE = {"acc": "Accepted", "pk": "Picked Up", "tr": "In Transit", "ar": "Arrived at Destination", "dl": "Delivered", "fl": "Delivery Failed"}
LABEL = {"acc": "✅ Accept Order", "rej": "🚫 Reject Order", "pk": "📦 Picked Up", "tr": "🚚 In Transit", "ar": "📍 Arrived", "dl": "🎉 Delivered", "fl": "⚠️ Delivery Failed"}
PREV = {"acc": ["Courier Assigned"], "pk": ["Accepted"], "tr": ["Picked Up"], "ar": ["In Transit"], "dl": ["Arrived at Destination"],
        "fl": ["Accepted", "Picked Up", "In Transit", "Arrived at Destination"]}
NEXT = {"Courier Assigned": ["acc", "rej"], "Accepted": ["pk", "fl"], "Picked Up": ["tr", "fl"], "In Transit": ["ar", "fl"], "Arrived at Destination": ["dl", "fl"]}
MENU = ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[[KeyboardButton(text="📦 Buyurtma yaratish"), KeyboardButton(text="🔍 Kuzatish")],
                                                          [KeyboardButton(text="📋 Buyurtmalarim"), KeyboardButton(text="🆘 Support")]])
class S(StatesGroup):
    frm = State(); to = State(); phone = State(); track = State(); sup = State()

async def send(chat, text, kb=None):
    if not bot or not chat: return None
    try: return await bot.send_message(chat, text, reply_markup=kb)
    except Exception as e: logging.warning("Telegram send xatosi: %s", e)

def card(o, full=True):
    t = f"📦 {o.tracking_number}\n{ICON.get(o.status,'')} Holat: {o.status}\n📍 {o.from_address} → {o.to_address}"
    return t + (f"\n👤 {o.receiver_name}\n📞 {o.phone}\n🕒 {o.created_at:%Y-%m-%d %H:%M}" if full else "")

def kb_courier(o):
    b = InlineKeyboardBuilder()
    for c in NEXT.get(o.status, []): b.button(text=LABEL[c], callback_data=f"k:{o.id}:{c}")
    return b.adjust(2).as_markup()

async def set_status(oid, status, note=""):
    db = SessionLocal()
    try:
        o = db.get(m.Order, oid)
        if not o: return
        o.status = status
        db.add(m.TrackingEvent(order_id=oid, status=status, note=note))
        if o.user_id: db.add(m.Notification(user_id=o.user_id, title=f"{o.tracking_number}: {status}", body=note or status))
        db.commit(); tn, tg = o.tracking_number, o.telegram_id
        sms.notify_order(db, o, status)  # qabul qiluvchi + egasi + SMS guruhi
    finally: db.close()
    update_text = f"{ICON.get(status, '📦')} Buyurtma holati yangilandi\n📦 {tn}\nHolat: {status}" + (f"\nIzoh: {note}" if note else "")
    await send(ADMIN_GROUP_ID, update_text)
    await send(tg, f"{ICON.get(status, '📦')} Buyurtma {tn} holati: {status}" + (f"\n{note}" if note else ""))

async def notify_courier_assignment(oid):
    """Notify the assigned courier after assignment from the web admin panel."""
    db = SessionLocal()
    try:
        o = db.get(m.Order, oid)
        if not o or not o.courier:
            return False
        courier_chat = o.courier.tg_id
        message = "👤 Sizga yangi buyurtma tayinlandi:\n" + card(o)
        keyboard = kb_courier(o)
    finally:
        db.close()
    return bool(await send(courier_chat, message, keyboard))



def db_order_for_message(oid):
    """Fetch order for a Telegram group notification; caller closes the session."""
    db = SessionLocal()
    try:
        o = db.get(m.Order, oid)
        if not o:
            return None
        # Return a detached lightweight object; card() only reads scalar fields.
        class Snapshot: pass
        snap = Snapshot()
        for field in ("tracking_number", "status", "from_address", "to_address", "receiver_name", "phone", "created_at"):
            setattr(snap, field, getattr(o, field))
        return snap
    finally:
        db.close()

def kb_courier_for_message(oid):
    db = SessionLocal()
    try:
        o = db.get(m.Order, oid)
        return kb_courier(o) if o else None
    finally:
        db.close()

async def notify_new_order(oid):
    db = SessionLocal(); o = db.get(m.Order, oid); text = "🆕 Yangi buyurtma!\n" + card(o); sms.notify_order(db, o, "New Order"); db.close()
    b = InlineKeyboardBuilder()
    b.button(text="Assign Courier", callback_data=f"a:{oid}"); b.button(text="Cancel Order", callback_data=f"c:{oid}"); b.button(text="Order Details", callback_data=f"d:{oid}")
    await send(ADMIN_GROUP_ID, text, b.adjust(2).as_markup())
    await set_status(oid, "Waiting for Courier", "Kuryer qidirilmoqda")

# ---------- Mijoz
@dp.message(CommandStart())
async def start(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer(f"Salom, {msg.from_user.first_name}! Parcel botiga xush kelibsiz.\nSizning Telegram ID: {msg.from_user.id}\n(Saytdagi Profil bo'limiga kiritsangiz, buyurtmalaringiz saytda ham ko'rinadi.)", reply_markup=MENU)

@dp.message(Command("courier"))
async def reg_courier(msg: Message):
    try: st = (await bot.get_chat_member(COURIER_GROUP_ID, msg.from_user.id)).status
    except Exception: st = "left"
    if st not in ("member", "administrator", "creator"): return await msg.answer("Siz kuryer guruhi a'zosi emassiz.")
    db = SessionLocal()
    if not db.query(m.Courier).filter_by(tg_id=str(msg.from_user.id)).first():
        db.add(m.Courier(tg_id=str(msg.from_user.id), name=msg.from_user.full_name)); db.commit()
    db.close(); await msg.answer("✅ Siz kuryer sifatida ro'yxatdan o'tdingiz. Buyurtmalar shu yerga keladi.\nJonli lokatsiya yuborsangiz, mijoz xaritada ko'radi.")

@dp.message(F.text == "📦 Buyurtma yaratish")
async def o1(msg: Message, state: FSMContext):
    await state.set_state(S.frm); await msg.answer("Jo'natish manzili?")
@dp.message(S.frm)
async def o2(msg: Message, state: FSMContext):
    await state.update_data(frm=msg.text); await state.set_state(S.to); await msg.answer("Yetkazish manzili?")
@dp.message(S.to)
async def o3(msg: Message, state: FSMContext):
    await state.update_data(to=msg.text); await state.set_state(S.phone); await msg.answer("Qabul qiluvchi telefon raqami?")
@dp.message(S.phone)
async def o4(msg: Message, state: FSMContext):
    d = await state.get_data(); await state.clear()
    db = SessionLocal()
    o = m.Order(tracking_number="PT" + str(random.randint(10**7, 10**8 - 1)), telegram_id=str(msg.from_user.id), receiver_name=msg.from_user.full_name,
                phone=msg.text, from_address=d["frm"], to_address=d["to"])
    db.add(o); db.commit(); db.add(m.TrackingEvent(order_id=o.id, status="New Order")); db.commit(); oid, tn = o.id, o.tracking_number; db.close()
    await msg.answer(f"✅ Buyurtma yaratildi!\nKuzatuv raqami: {tn}", reply_markup=MENU); await notify_new_order(oid)

@dp.message(F.text == "🔍 Kuzatish")
async def t1(msg: Message, state: FSMContext):
    await state.set_state(S.track); await msg.answer("Kuzatuv raqamini yuboring (masalan PT12345678):")
@dp.message(S.track)
async def t2(msg: Message, state: FSMContext):
    await state.clear(); db = SessionLocal(); o = db.query(m.Order).filter_by(tracking_number=msg.text.strip().upper()).first()
    if not o: await msg.answer("❌ Bunday posilka topilmadi.")
    else: await msg.answer(card(o, False) + "\n\n" + "\n".join(f"{ICON.get(e.status,'')} {e.status} — {e.created_at:%m-%d %H:%M}" for e in o.events))
    db.close()

@dp.message(F.text == "📋 Buyurtmalarim")
async def mine(msg: Message):
    db = SessionLocal(); os_ = db.query(m.Order).filter_by(telegram_id=str(msg.from_user.id)).order_by(m.Order.id.desc()).limit(10).all()
    await msg.answer("\n\n".join(card(o, False) for o in os_) or "Hali buyurtmalar yo'q."); db.close()

@dp.message(F.text == "🆘 Support")
async def s1(msg: Message, state: FSMContext):
    await state.set_state(S.sup); await msg.answer("Muammongizni yozing:")
@dp.message(S.sup)
async def s2(msg: Message, state: FSMContext):
    await state.clear(); db = SessionLocal()
    db.add(m.SupportMessage(name=msg.from_user.full_name, email=f"tg:{msg.from_user.id}", message=msg.text)); db.commit(); db.close()
    await msg.answer("✅ Murojaatingiz qabul qilindi.", reply_markup=MENU)
    await send(ADMIN_GROUP_ID, f"🆘 Support: {msg.from_user.full_name} (id {msg.from_user.id})\n{msg.text}")

# ---------- Kuryer lokatsiyasi
@dp.message(F.location)
@dp.edited_message(F.location)
async def loc(msg: Message):
    db = SessionLocal(); c = db.query(m.Courier).filter_by(tg_id=str(msg.from_user.id)).first()
    if c:
        o = db.query(m.Order).filter(m.Order.courier_id == c.id, m.Order.status.in_(["Accepted", "Picked Up", "In Transit"])).order_by(m.Order.id.desc()).first()
        if o: db.add(m.CourierLocation(courier_id=c.id, order_id=o.id, lat=msg.location.latitude, lng=msg.location.longitude)); db.commit()
    db.close()

# ---------- Admin guruhi
def admin_only(cb: CallbackQuery): return cb.message.chat.id == ADMIN_GROUP_ID

@dp.callback_query(F.data.startswith("a:"))
async def assign_menu(cb: CallbackQuery):
    if not admin_only(cb): return await cb.answer("Ruxsat yo'q", show_alert=True)
    oid = int(cb.data[2:]); db = SessionLocal(); cs = db.query(m.Courier).filter_by(active=True).all(); db.close()
    if not cs: return await cb.answer("Kuryerlar yo'q. Kuryer botga /courier yozsin.", show_alert=True)
    b = InlineKeyboardBuilder()
    for c in cs: b.button(text=c.name, callback_data=f"as:{oid}:{c.id}")
    await cb.message.reply("Kuryerni tanlang:", reply_markup=b.adjust(1).as_markup()); await cb.answer()

@dp.callback_query(F.data.startswith("as:"))
async def assign(cb: CallbackQuery):
    if not admin_only(cb): return await cb.answer("Ruxsat yo'q", show_alert=True)
    _, oid, cid = cb.data.split(":"); oid, cid = int(oid), int(cid); db = SessionLocal(); o = db.get(m.Order, oid); c = db.get(m.Courier, cid)
    if not o or not c or not c.active:
        db.close(); return await cb.answer("Buyurtma yoki kuryer topilmadi", show_alert=True)
    if o.status not in ("New Order", "Waiting for Courier", "Courier Assigned"):
        db.close(); return await cb.answer("Bu buyurtmani endi tayinlab bo'lmaydi", show_alert=True)
    o.courier_id = cid; db.commit(); o.status = "Courier Assigned"; db.commit(); text, tg, name = "👤 Sizga yangi buyurtma:\n" + card(o) + f"\n🏠 Kimdan: {o.from_address}", c.tg_id, c.name; db.close()
    await set_status(oid, "Courier Assigned", f"Kuryer: {name}")
    db = SessionLocal(); o = db.get(m.Order, oid); kb = kb_courier(o); db.close()
    private_sent = await send(tg, text, kb)
    group_sent = await send(COURIER_GROUP_ID, f"📣 Kuryerga biriktirilgan buyurtma: {name}\n" + card(db_order_for_message(oid), True), kb_courier_for_message(oid))
    if not private_sent and not group_sent:
        await cb.answer("Kuryerga xabar yuborilmadi. Kuryer botga /start yuborsin.", show_alert=True)
        return
    await cb.message.edit_text(cb.message.text + f"\n\n✅ Kuryer: {name}"); await cb.answer()

@dp.callback_query(F.data.startswith("c:"))
async def cancel(cb: CallbackQuery):
    if not admin_only(cb): return await cb.answer("Ruxsat yo'q", show_alert=True)
    oid = int(cb.data[2:]); db = SessionLocal(); o = db.get(m.Order, oid); ok = o.status not in ("Delivered", "Cancelled"); ct = o.courier.tg_id if o.courier else None; db.close()
    if not ok: return await cb.answer("Bekor qilib bo'lmaydi", show_alert=True)
    await set_status(oid, "Cancelled", "Admin bekor qildi"); await send(ct, f"❌ Buyurtma #{oid} bekor qilindi.")
    await cb.message.edit_text(cb.message.text + "\n\n❌ Bekor qilindi"); await cb.answer()

@dp.callback_query(F.data.startswith("d:"))
async def details(cb: CallbackQuery):
    if not admin_only(cb): return await cb.answer("Ruxsat yo'q", show_alert=True)
    db = SessionLocal(); o = db.get(m.Order, int(cb.data[2:])); t = card(o) + "\n\n" + "\n".join(f"{e.status} — {e.created_at:%m-%d %H:%M}" for e in o.events) + (f"\n🚚 Kuryer: {o.courier.name}" if o.courier else ""); db.close()
    await cb.message.reply(t); await cb.answer()

# ---------- Kuryer harakatlari (faqat tayinlangan kuryer)
@dp.callback_query(F.data.startswith("k:"))
async def courier_action(cb: CallbackQuery):
    _, oid, code = cb.data.split(":"); oid = int(oid); db = SessionLocal(); o = db.get(m.Order, oid)
    if not o or not o.courier or o.courier.tg_id != str(cb.from_user.id): db.close(); return await cb.answer("Bu buyurtma sizga tayinlanmagan!", show_alert=True)
    if o.status not in (PREV.get(code) or ["Courier Assigned"]): db.close(); return await cb.answer("Bu amal hozir mumkin emas", show_alert=True)
    cname = o.courier.name; db.close()
    if code == "rej":
        db = SessionLocal(); db.get(m.Order, oid).courier_id = None; db.commit(); db.close()
        await set_status(oid, "Waiting for Courier", f"{cname} rad etdi")
        await send(ADMIN_GROUP_ID, f"🚫 {cname} #{oid} buyurtmani rad etdi. Boshqa kuryer tayinlang.")
        await cb.message.edit_text(cb.message.text + "\n\n🚫 Rad etildi")
    else:
        await set_status(oid, CODE[code], f"Kuryer: {cname}")
        await send(ADMIN_GROUP_ID, f"{ICON[CODE[code]]} #{oid}: {CODE[code]} ({cname})")
        db = SessionLocal(); o = db.get(m.Order, oid); kb = kb_courier(o); db.close()
        await cb.message.edit_text(cb.message.text.split("\n\n✔")[0] + f"\n\n✔ {CODE[code]}", reply_markup=kb)
    await cb.answer("OK")

_task = None
WEBHOOK_PATH = "/api/telegram/webhook"
# Telegram faqat A-Z a-z 0-9 _ - qabul qiladi; SECRET_KEY dan olinadi, alohida sozlash shart emas
WEBHOOK_SECRET = hashlib.sha256(("tg-webhook:" + SECRET_KEY).encode()).hexdigest()[:48]


async def feed_update(data: dict):
    """main.py dagi webhook endpoint shu yerga yuboradi."""
    if bot: await dp.feed_update(bot, Update.model_validate(data, context={"bot": bot}))


async def start_bot():
    global _task
    if not bot: return logging.warning("BOT_TOKEN yo'q — bot ishga tushmadi")
    if PUBLIC_URL and not USE_POLLING:
        # Webhook: bepul Render serveri uxlab qolsa ham, Telegram xabar yuborganda uni uyg'otadi
        try:
            await bot.set_webhook(PUBLIC_URL + WEBHOOK_PATH, secret_token=WEBHOOK_SECRET, allowed_updates=dp.resolve_used_update_types())
            logging.info("Telegram webhook o'rnatildi: %s", PUBLIC_URL + WEBHOOK_PATH)
        except Exception as e: logging.error("Webhook o'rnatilmadi: %s", e)
        return
    try: await bot.delete_webhook(drop_pending_updates=True)
    except Exception as e: logging.warning(e)
    _task = asyncio.create_task(dp.start_polling(bot, handle_signals=False))  # lokal ishlab chiqish uchun


async def stop_bot():
    if _task: _task.cancel()
    if bot: await bot.session.close()
