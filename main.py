from fastapi import FastAPI
from typing import List
from pydantic import BaseModel

app = FastAPI()

# Placeholder for MySQL connection string
MYSQL_URL = 'mysql://root:ypyHCakNsvsfajVFJOAhWHldjZTqGKRA@switchyard.proxy.rlwy.net:11646/railway'

class Product(BaseModel):
    id: int
    name: str
    price: float

class ProductsResponse(BaseModel):
    products: List[Product]

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/products", response_model=ProductsResponse)
def get_products() -> ProductsResponse:
    # Dummy data for now
    return ProductsResponse(products=[
        Product(id=1, name="Product A", price=10.99),
        Product(id=2, name="Product B", price=15.49),
        Product(id=3, name="Product C", price=7.99)
    ]) 