import os
from sqlalchemy import create_engine, Column, Integer, String, DateTime, Boolean
from sqlalchemy.orm import sessionmaker, declarative_base, Session
from datetime import datetime

raw_url = os.getenv('DATABASE_URL')
if not raw_url:
    raise RuntimeError('DATABASE_URL environment variable must be set')
if raw_url.startswith('mysql://'):
    DATABASE_URL = 'mysql+mysqlconnector://' + raw_url[len('mysql://'):]
else:
    DATABASE_URL = raw_url

engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class PrintfulStore(Base):
    __tablename__ = 'printful_store'
    id = Column(Integer, primary_key=True, index=True)
    token = Column(String(255), nullable=False)
    store_id = Column(String(64), nullable=False)
    token_generation_date = Column(DateTime, nullable=False, default=datetime.utcnow)

class EnrichedProduct(Base):
    __tablename__ = 'enriched_products'
    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(String(64), unique=True, index=True, nullable=False)  # External product ID
    source = Column(String(32), nullable=False, default='printful')  # Source of the product
    audience = Column(String(64), nullable=True)  # e.g., 'men', 'women', 'kids', 'unisex'
    category = Column(String(64), nullable=True)  # e.g., 't-shirts', 'hoodies', 'accessories'
    featured = Column(Boolean, nullable=False, default=False)  # Flag for featured products
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close() 