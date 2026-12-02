from datetime import datetime
from sqlalchemy import Column, Integer, String, Text, Float, Boolean, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from .database import Base

now = datetime.utcnow


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True); email = Column(String, unique=True, index=True); password = Column(String)
    name = Column(String, default=""); phone = Column(String, default=""); address = Column(String, default="")
    telegram_id = Column(String, nullable=True); created_at = Column(DateTime, default=now)


class Courier(Base):
    __tablename__ = "couriers"
    id = Column(Integer, primary_key=True); tg_id = Column(String, unique=True); name = Column(String); active = Column(Boolean, default=True)


class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True); tracking_number = Column(String, unique=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True); telegram_id = Column(String, nullable=True)
    receiver_name = Column(String, default=""); phone = Column(String, default="")
    from_address = Column(String); to_address = Column(String); status = Column(String, default="New Order")
    courier_id = Column(Integer, ForeignKey("couriers.id"), nullable=True); eta = Column(DateTime, nullable=True)
    notify_group = Column(Boolean, default=True)  # holat o'zgarganda SMS guruhiga ham xabar yuborilsinmi
    created_at = Column(DateTime, default=now)
    courier = relationship("Courier"); events = relationship("TrackingEvent", backref="order", order_by="TrackingEvent.id")


class TrackingEvent(Base):
    __tablename__ = "tracking_events"
    id = Column(Integer, primary_key=True); order_id = Column(Integer, ForeignKey("orders.id"))
    status = Column(String); note = Column(String, default=""); created_at = Column(DateTime, default=now)


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True); user_id = Column(Integer, ForeignKey("users.id"))
    title = Column(String); body = Column(String, default=""); read = Column(Boolean, default=False); created_at = Column(DateTime, default=now)


class SupportMessage(Base):
    __tablename__ = "support_messages"
    id = Column(Integer, primary_key=True); user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    name = Column(String); email = Column(String); message = Column(Text); status = Column(String, default="Open"); created_at = Column(DateTime, default=now)


class CourierLocation(Base):
    __tablename__ = "courier_locations"
    id = Column(Integer, primary_key=True); courier_id = Column(Integer, ForeignKey("couriers.id")); order_id = Column(Integer, ForeignKey("orders.id"))
    lat = Column(Float); lng = Column(Float); created_at = Column(DateTime, default=now)


class SmsGroup(Base):
    """Foydalanuvchining SMS guruhi: shu raqamlarga buyurtma holati haqida SMS boradi."""
    __tablename__ = "sms_group"
    id = Column(Integer, primary_key=True); user_id = Column(Integer, ForeignKey("users.id"), index=True)
    name = Column(String, default=""); phone = Column(String); active = Column(Boolean, default=True); created_at = Column(DateTime, default=now)


class SmsLog(Base):
    __tablename__ = "sms_log"
    id = Column(Integer, primary_key=True); user_id = Column(Integer, nullable=True, index=True)
    phone = Column(String); message = Column(String); status = Column(String)  # sent | failed
    created_at = Column(DateTime, default=now, index=True)
