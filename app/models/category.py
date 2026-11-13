import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import Base, utcnow


class Category(Base):
    __tablename__ = "categories"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    server_id = Column(UUID(as_uuid=True), ForeignKey("servers.id"), nullable=False)
    name = Column(String(100), nullable=False)
    position = Column(Integer, default=0)
    created_at = Column(DateTime, default=utcnow)

    server = relationship("Server", back_populates="categories")
    channels = relationship("Channel", back_populates="category")
