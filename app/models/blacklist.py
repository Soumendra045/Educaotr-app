from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.sql import func

from app.db.session import Base


class BlacklistedUser(Base):
    """
    Tracks blacklisted educators/applicants.
    user_id is nullable so pending or rejected applicants (not yet in `users`)
    can also be blacklisted by email / phone_number and blocked from re-applying.
    """

    __tablename__ = "blacklisted_users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
        index=True,
    )
    email = Column(String(255), nullable=False, unique=True, index=True)
    phone_number = Column(String(20), nullable=True, index=True)
    reason = Column(Text, nullable=True)
    blacklisted_by_user_id = Column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    blacklisted_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
