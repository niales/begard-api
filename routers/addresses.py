from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from typing import List

from db import get_db, User, Address
from schemas.addresses import AddressCreate, AddressRead, AddressUpdate
from auth import current_active_user
from utils.logging import log_error

router = APIRouter(prefix="/addresses", tags=["addresses"])

@router.post("/", response_model=AddressRead, status_code=status.HTTP_201_CREATED)
async def create_address(
    address: AddressCreate,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Create a new address for the current user"""
    
    # Create address
    db_address = Address(
        user_id=user.id,
        label=address.label,
        name=address.name,
        line1=address.line1,
        line2=address.line2,
        city=address.city,
        state=address.state,
        postal_code=address.postal_code,
        country=address.country,
        phone_number=address.phone_number,
        is_default_shipping=address.is_default_shipping,
        is_default_billing=address.is_default_billing,
    )
    
    # If this is the first address or marked as default, update other addresses
    if address.is_default_shipping:
        stmt = select(Address).where(
            and_(
                Address.user_id == user.id,
                Address.is_default_shipping == True
            )
        )
        result = await db.execute(stmt)
        existing_default = result.scalars().all()
        
        for existing in existing_default:
            existing.is_default_shipping = False
    
    if address.is_default_billing:
        stmt = select(Address).where(
            and_(
                Address.user_id == user.id,
                Address.is_default_billing == True
            )
        )
        result = await db.execute(stmt)
        existing_default = result.scalars().all()
        
        for existing in existing_default:
            existing.is_default_billing = False
    
    db.add(db_address)
    await db.commit()
    await db.refresh(db_address)
    
    return db_address

@router.get("/", response_model=List[AddressRead])
async def get_addresses(
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Get all addresses for the current user"""
    stmt = select(Address).where(Address.user_id == user.id)
    result = await db.execute(stmt)
    return result.scalars().all()

@router.get("/{address_id}", response_model=AddressRead)
async def get_address(
    address_id: int,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Get a specific address by ID"""
    stmt = select(Address).where(
        and_(
            Address.id == address_id,
            Address.user_id == user.id
        )
    )
    result = await db.execute(stmt)
    address = result.scalars().first()
    
    if not address:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Address not found"
        )
    
    return address

@router.put("/{address_id}", response_model=AddressRead)
async def update_address(
    address_id: int,
    address_update: AddressUpdate,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Update an existing address"""
    # Get the address
    stmt = select(Address).where(
        and_(
            Address.id == address_id,
            Address.user_id == user.id
        )
    )
    result = await db.execute(stmt)
    address = result.scalars().first()
    
    if not address:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Address not found"
        )
    
    # Update address fields if provided
    update_data = address_update.dict(exclude_unset=True)
    
    # Handle default flags
    if "is_default_shipping" in update_data and update_data["is_default_shipping"]:
        stmt = select(Address).where(
            and_(
                Address.user_id == user.id,
                Address.is_default_shipping == True,
                Address.id != address_id
            )
        )
        result = await db.execute(stmt)
        existing_default = result.scalars().all()
        
        for existing in existing_default:
            existing.is_default_shipping = False
    
    if "is_default_billing" in update_data and update_data["is_default_billing"]:
        stmt = select(Address).where(
            and_(
                Address.user_id == user.id,
                Address.is_default_billing == True,
                Address.id != address_id
            )
        )
        result = await db.execute(stmt)
        existing_default = result.scalars().all()
        
        for existing in existing_default:
            existing.is_default_billing = False
    
    # Apply updates
    for key, value in update_data.items():
        setattr(address, key, value)
    
    await db.commit()
    await db.refresh(address)
    
    return address

@router.delete("/{address_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_address(
    address_id: int,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Delete an address"""
    stmt = select(Address).where(
        and_(
            Address.id == address_id,
            Address.user_id == user.id
        )
    )
    result = await db.execute(stmt)
    address = result.scalars().first()
    
    if not address:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Address not found"
        )
    
    await db.delete(address)
    await db.commit()
    
    return None

@router.post("/{address_id}/set-default-shipping", response_model=AddressRead)
async def set_default_shipping(
    address_id: int,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Set an address as the default shipping address"""
    stmt = select(Address).where(
        and_(
            Address.id == address_id,
            Address.user_id == user.id
        )
    )
    result = await db.execute(stmt)
    address = result.scalars().first()
    
    if not address:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Address not found"
        )
    
    # Clear any existing default shipping addresses
    stmt = select(Address).where(
        and_(
            Address.user_id == user.id,
            Address.is_default_shipping == True,
            Address.id != address_id
        )
    )
    result = await db.execute(stmt)
    existing_default = result.scalars().all()
    
    for existing in existing_default:
        existing.is_default_shipping = False
    
    # Set new default
    address.is_default_shipping = True
    
    await db.commit()
    await db.refresh(address)
    
    return address

@router.post("/{address_id}/set-default-billing", response_model=AddressRead)
async def set_default_billing(
    address_id: int,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Set an address as the default billing address"""
    stmt = select(Address).where(
        and_(
            Address.id == address_id,
            Address.user_id == user.id
        )
    )
    result = await db.execute(stmt)
    address = result.scalars().first()
    
    if not address:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Address not found"
        )
    
    # Clear any existing default billing addresses
    stmt = select(Address).where(
        and_(
            Address.user_id == user.id,
            Address.is_default_billing == True,
            Address.id != address_id
        )
    )
    result = await db.execute(stmt)
    existing_default = result.scalars().all()
    
    for existing in existing_default:
        existing.is_default_billing = False
    
    # Set new default
    address.is_default_billing = True
    
    await db.commit()
    await db.refresh(address)
    
    return address 