from fastapi import FastAPI, Depends
from typing import List
from pydantic import BaseModel
import os
import requests
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, Column, Integer, String, DateTime
from sqlalchemy.orm import sessionmaker, declarative_base, Session
from datetime import datetime, timedelta

app = FastAPI()

# SQLAlchemy setup
DATABASE_URL = 'mysql+mysqlconnector://root:ypyHCakNsvsfajVFJOAhWHldjZTqGKRA@switchyard.proxy.rlwy.net:11646/railway'
engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class PrintfulStore(Base):
    __tablename__ = 'printful_store'
    id = Column(Integer, primary_key=True, index=True)
    token = Column(String(255), nullable=False)
    store_id = Column(String(64), nullable=False)
    token_generation_date = Column(DateTime, nullable=False, default=datetime.utcnow)

# In-memory cache for PrintfulStore data
_printful_store_cache = {
    'data': None,
    'timestamp': None
}
CACHE_DURATION = timedelta(hours=24)

# Dependency to get DB session
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

class Product(BaseModel):
    id: int
    name: str
    variants: int
    price: float
    thumbnail_url: str
    is_ignored: bool
    external_id: str

class ProductsResponse(BaseModel):
    products: List[Product]

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/products", response_model=ProductsResponse)
def get_products(db: Session = Depends(get_db)) -> ProductsResponse:
    now = datetime.utcnow()
    # Check cache
    if (
        _printful_store_cache['data'] is not None and
        _printful_store_cache['timestamp'] is not None and
        now - _printful_store_cache['timestamp'] < CACHE_DURATION
    ):
        store = _printful_store_cache['data']
    else:
        store = db.query(PrintfulStore).first()
        if not store:
            return JSONResponse(status_code=500, content={"error": "Printful store not found in database"})
        _printful_store_cache['data'] = store
        _printful_store_cache['timestamp'] = now
    api_key = store.token
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-PF-Store-Id": store.store_id
    }
    response = requests.get("https://api.printful.com/store/products", headers=headers)
    if response.status_code != 200:
        return JSONResponse(status_code=response.status_code, content={"error": response.text})
    data = response.json()
    products = []
    for item in data.get("result", []):
        products.append(Product(
            id=item.get("id", 0),
            external_id=item.get("external_id", 0),
            variants=item.get("variants", []),
            thumbnail_url=item.get("thumbnail_url", ""),
            is_ignored=item.get("is_ignored", False),
            name=item.get("name", "Unknown Product"),
            price=0.0  # Printful's product list does not include price, would need another call for variant info
        ))
    return ProductsResponse(products=products) 