from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, String

from app.db.session import Base


class States(Base):
    __tablename__ = "states"

    id = Column(Integer, primary_key=True, autoincrement=True)
    state_name = Column(String(255), nullable=False, unique=True)
    state_code = Column(String(50), nullable=False, unique=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
