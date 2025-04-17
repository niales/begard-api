import os
from sqlalchemy import create_engine, Column, Integer, String, DateTime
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

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close() 