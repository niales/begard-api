from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import update, delete
from sqlalchemy.orm import selectinload

from db import User, Item, get_db
from schemas.items import ItemCreate, ItemRead, ItemUpdate
from routers.auth import get_current_active_user

router = APIRouter(prefix="/items", tags=["items"])

@router.get("/", response_model=List[ItemRead])
async def read_items(
    skip: int = 0, 
    limit: int = 100,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Item).where(Item.owner_id == current_user.id).offset(skip).limit(limit)
    result = await db.execute(stmt)
    items = result.scalars().all()
    return items

@router.post("/", response_model=ItemRead)
async def create_item(
    item: ItemCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    db_item = Item(**item.dict(), owner_id=current_user.id)
    db.add(db_item)
    await db.commit()
    await db.refresh(db_item)
    return db_item

@router.get("/{item_id}", response_model=ItemRead)
async def read_item(
    item_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Item).where(Item.id == item_id)
    result = await db.execute(stmt)
    db_item = result.scalars().first()
    
    if db_item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    
    # Check ownership
    if db_item.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not enough permissions")
    
    return db_item

@router.patch("/{item_id}", response_model=ItemRead)
async def update_item(
    item_id: int,
    item_update: ItemUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    # Get item
    stmt = select(Item).where(Item.id == item_id)
    result = await db.execute(stmt)
    db_item = result.scalars().first()
    
    if db_item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    
    # Check ownership
    if db_item.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not enough permissions")
    
    # Update item fields
    update_data = item_update.dict(exclude_unset=True)
    for key, value in update_data.items():
        setattr(db_item, key, value)
    
    await db.commit()
    await db.refresh(db_item)
    
    return db_item

@router.delete("/{item_id}")
async def delete_item(
    item_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    # Get item
    stmt = select(Item).where(Item.id == item_id)
    result = await db.execute(stmt)
    db_item = result.scalars().first()
    
    if db_item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    
    # Check ownership
    if db_item.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not enough permissions")
    
    await db.delete(db_item)
    await db.commit()
    
    return {"detail": "Item deleted"} 