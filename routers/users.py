from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from typing import List, Optional
from sqlalchemy.exc import IntegrityError

from db import get_db, User, Address
from schemas.users import UserRead, UserCreate, UserUpdate
from schemas.addresses import AddressCreate, AddressRead, AddressUpdate
from auth import (
    check_password_length,
    current_active_user,
    current_superuser,
    get_password_hash,
    verify_password,
)
from fastapi_users.exceptions import InvalidPasswordException
from utils.logging import log_error

router = APIRouter(prefix="/users", tags=["users"])

def _require_valid_password(password: Optional[str]) -> None:
    try:
        check_password_length(password or "")
    except InvalidPasswordException as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=e.reason)

@router.get("/me", response_model=UserRead)
async def read_user_me(
    current_user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    print("Custom /users/me route was hit!")
    # Fetch the user again with addresses eagerly loaded
    stmt = select(User).options(
        selectinload(User.addresses)
    ).where(User.id == current_user.id)
    result = await db.execute(stmt)
    user_with_addresses = result.scalars().first()

    if not user_with_addresses:
         # This shouldn't happen if current_user exists, but good practice
         raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Explicitly create the Pydantic model from the ORM object
    # This ensures validation uses the object with addresses already loaded.
    return UserRead.model_validate(user_with_addresses)

@router.put("/me", response_model=UserRead)
@router.patch("/me", response_model=UserRead)
async def update_user_me(
    user: UserUpdate,
    current_user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    # A stolen session alone must not be enough to take over the account
    if "password" in user.model_fields_set:
        if not verify_password(user.current_password or "", current_user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current password is missing or incorrect"
            )
        _require_valid_password(user.password)

    try:
        # Update user attributes
        update_data = user.model_dump(exclude_unset=True, exclude={"current_password"})
        
        # Handle password hashing if provided
        if "password" in update_data:
            update_data["hashed_password"] = get_password_hash(update_data.pop("password"))
        
        for key, value in update_data.items():
            if key not in ["is_active", "is_superuser", "is_verified", "email"]:  # Don't allow changing these fields
                setattr(current_user, key, value)
        
        await db.commit()
        
        # Reload the user with addresses to avoid the greenlet error
        stmt = select(User).options(
            selectinload(User.addresses)
        ).where(User.id == current_user.id)
        result = await db.execute(stmt)
        updated_user = result.scalars().first()
        
        return UserRead.model_validate(updated_user)
    
    except IntegrityError as e:
        await db.rollback()
        error_message = str(e)
        if "ix_users_email" in error_message:
            await log_error(
                db=db,
                module="users",
                function="update_user_me",
                message=f"User attempted to update with existing email: {error_message}",
                level="WARNING",
                exception=e,
                related_user_id=current_user.id
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email already registered. Please use a different email address."
            )
        else:
            await log_error(
                db=db,
                module="users",
                function="update_user_me",
                message=f"Database integrity error during user update: {error_message}",
                level="ERROR",
                exception=e,
                related_user_id=current_user.id
            )
            raise
    except Exception as e:
        await db.rollback()
        await log_error(
            db=db,
            module="users",
            function="update_user_me",
            message=f"Unexpected error during user update: {str(e)}",
            level="ERROR",
            exception=e,
            related_user_id=current_user.id
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update user profile"
        )

# Admin endpoints for user management
@router.get("/", response_model=List[UserRead])
async def get_users(
    skip: int = 0,
    limit: int = 100,
    superuser: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(User).options(
        selectinload(User.addresses)
    ).offset(skip).limit(limit)
    result = await db.execute(stmt)
    users = result.scalars().all()
    return users

@router.get("/{user_id}", response_model=UserRead)
async def get_user(
    user_id: int,
    superuser: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(User).options(
        selectinload(User.addresses)
    ).where(User.id == user_id)
    result = await db.execute(stmt)
    user = result.scalars().first()
    
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    
    return user

@router.put("/{user_id}", response_model=UserRead)
async def update_user(
    user_id: int,
    user_update: UserUpdate,
    superuser: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    if "password" in user_update.model_fields_set:
        _require_valid_password(user_update.password)

    try:
        stmt = select(User).where(User.id == user_id)
        result = await db.execute(stmt)
        db_user = result.scalars().first()
        
        if not db_user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        
        # Update user attributes
        update_data = user_update.model_dump(exclude_unset=True, exclude={"current_password"})
        
        # Handle password hashing if provided
        if "password" in update_data:
            update_data["hashed_password"] = get_password_hash(update_data.pop("password"))
        
        for key, value in update_data.items():
            if key not in ["is_active", "is_superuser", "is_verified", "email"]:  # Don't allow changing these fields
                setattr(db_user, key, value)
        
        await db.commit()
        
        # Reload the user with addresses to avoid the greenlet error
        stmt = select(User).options(
            selectinload(User.addresses)
        ).where(User.id == user_id)
        result = await db.execute(stmt)
        updated_user = result.scalars().first()
        
        return UserRead.model_validate(updated_user)
    
    except IntegrityError as e:
        await db.rollback()
        error_message = str(e)
        if "ix_users_email" in error_message:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email already registered. Please use a different email address."
            )
        else:
            # Re-raise the original exception for other integrity errors
            raise

@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int,
    superuser: User = Depends(current_superuser),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    user = result.scalars().first()
    
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    
    # Delete the user
    await db.delete(user)
    await db.commit()
    
    return None

# User address endpoints
@router.post("/me/addresses", response_model=AddressRead)
async def create_address(
    address: AddressCreate,
    current_user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        db_address = Address(**address.model_dump(), user_id=current_user.id)
        db.add(db_address)
        await db.commit()
        await db.refresh(db_address)
        
        return db_address
    except Exception as e:
        await db.rollback()
        await log_error(
            db=db,
            module="users",
            function="create_address",
            message=f"Failed to create address for user: {str(e)}",
            level="ERROR",
            exception=e,
            related_user_id=current_user.id
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create address"
        )

@router.get("/me/addresses", response_model=List[AddressRead])
async def get_addresses(
    current_user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Address).where(Address.user_id == current_user.id)
    result = await db.execute(stmt)
    addresses = result.scalars().all()
    
    return addresses

@router.get("/me/addresses/{address_id}", response_model=AddressRead)
async def get_address(
    address_id: int,
    current_user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Address).where(Address.id == address_id, Address.user_id == current_user.id)
    result = await db.execute(stmt)
    address = result.scalars().first()
    
    if not address:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Address not found")
    
    return address

@router.put("/me/addresses/{address_id}", response_model=AddressRead)
async def update_address(
    address_id: int,
    address: AddressUpdate,
    current_user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        stmt = select(Address).where(Address.id == address_id, Address.user_id == current_user.id)
        result = await db.execute(stmt)
        db_address = result.scalars().first()
        
        if not db_address:
            await log_error(
                db=db,
                module="users",
                function="update_address",
                message=f"User attempted to update non-existent address {address_id}",
                level="WARNING",
                related_user_id=current_user.id
            )
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Address not found")
        
        # Update address attributes
        update_data = address.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            setattr(db_address, key, value)
        
        await db.commit()
        await db.refresh(db_address)
        
        return db_address
    except HTTPException:
        # Re-raise HTTP exceptions (like 404)
        raise
    except Exception as e:
        await db.rollback()
        await log_error(
            db=db,
            module="users",
            function="update_address",
            message=f"Failed to update address {address_id}: {str(e)}",
            level="ERROR",
            exception=e,
            related_user_id=current_user.id
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update address"
        )

@router.delete("/me/addresses/{address_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_address(
    address_id: int,
    current_user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_db)
):
    try:
        stmt = select(Address).where(Address.id == address_id, Address.user_id == current_user.id)
        result = await db.execute(stmt)
        address = result.scalars().first()
        
        if not address:
            await log_error(
                db=db,
                module="users",
                function="delete_address",
                message=f"User attempted to delete non-existent address {address_id}",
                level="WARNING",
                related_user_id=current_user.id
            )
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Address not found")
        
        await db.delete(address)
        await db.commit()
        
        return None
    except HTTPException:
        # Re-raise HTTP exceptions (like 404)
        raise
    except Exception as e:
        await db.rollback()
        await log_error(
            db=db,
            module="users",
            function="delete_address",
            message=f"Failed to delete address {address_id}: {str(e)}",
            level="ERROR",
            exception=e,
            related_user_id=current_user.id
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete address"
        ) 