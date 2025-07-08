from typing import Optional, List, Any, Dict, Union
from pydantic import BaseModel, Field, field_validator

class Product(BaseModel):
    id: int
    name: str
    variants: int
    price: float
    thumbnail_url: str
    is_ignored: bool
    external_id: str
    source: str = Field(default="printful")
    audience: Optional[str] = None
    category: Optional[str] = None
    featured: Optional[bool] = None
    begard_approved: Optional[bool] = None
    custom_description: Optional[str] = None
    for_sale: Optional[bool] = None

class ProductsResponse(BaseModel):
    products: List[Product]
    total: int
    limit: int
    offset: int

class SyncProduct(BaseModel):
    id: Optional[int]
    external_id: Optional[str]
    name: Optional[str]
    variants: Optional[int]
    synced: Optional[int]
    thumbnail_url: Optional[str]
    is_ignored: Optional[bool]
    source: Optional[str] = Field(default="printful")

class ProductInfo(BaseModel):
    variant_id: Optional[int]
    product_id: Optional[int]
    image: Optional[str]
    name: Optional[str]

class FileInfo(BaseModel):
    type: Optional[str] = None
    id: Optional[int] = None
    url: Optional[str] = None
    options: Optional[Any] = None  # Accepts list, dict, or missing
    hash: Optional[str] = None
    filename: Optional[str] = None
    mime_type: Optional[str] = None
    size: Optional[int] = None
    width: Optional[int] = None
    height: Optional[int] = None
    dpi: Optional[int] = None
    status: Optional[str] = None
    created: Optional[int] = None
    thumbnail_url: Optional[str] = None
    preview_url: Optional[str] = None
    visible: Optional[bool] = None
    is_temporary: Optional[bool] = None
    stitch_count_tier: Optional[str] = None

class OptionInfo(BaseModel):
    id: Optional[str] = None
    value: Optional[Any] = None  # Accepts string, list, bool, etc.

class SyncVariant(BaseModel):
    id: Optional[int]
    external_id: Optional[str]
    sync_product_id: Optional[int]
    name: Optional[str]
    design_name: Optional[str] = None
    color_name: Optional[str] = None
    size_name: Optional[str] = None
    synced: Optional[bool]
    variant_id: Optional[int]
    retail_price: Optional[str]
    currency: Optional[str]
    is_ignored: Optional[bool]
    sku: Optional[str]
    product: Optional[ProductInfo]
    files: Optional[List[FileInfo]]
    options: Optional[List[OptionInfo]]
    main_category_id: Optional[int]
    warehouse_product_id: Optional[int]
    warehouse_product_variant_id: Optional[int]
    size: Optional[str]
    color: Optional[str]
    availability_status: Optional[str]
    begard_approved: Optional[bool] = None

class ProductDetailResponse(BaseModel):
    sync_product: Optional[SyncProduct]
    sync_variants: Optional[List[SyncVariant]]
    source: str = Field(default="printful")
    audience: Optional[str] = None
    category: Optional[str] = None
    featured: Optional[bool] = None
    begard_approved: Optional[bool] = None
    custom_description: Optional[str] = None
    for_sale: Optional[bool] = None

class ThemeResponse(BaseModel):
    id: int
    name: str
    active: bool
    created_at: Optional[Any] = None
    updated_at: Optional[Any] = None

class ThemeUpdate(BaseModel):
    name: str

class Variant(BaseModel):
    """
    Represents a product variant with enriched data
    This is a model for internal use to represent enriched variants
    """
    id: int
    product_id: int
    name: str
    color: Optional[str] = None
    size: Optional[str] = None
    options: Optional[List[Union[Dict[str, Any], OptionInfo]]] = None
    begard_approved: Optional[bool] = None
    # Add any other fields needed for variants 
    
    @field_validator('options')
    @classmethod
    def normalize_options(cls, v):
        if v is None:
            return v
        
        normalized_options = []
        for option in v:
            if isinstance(option, dict):
                normalized_options.append(option)
            elif hasattr(option, 'model_dump'):
                # Pydantic v2 method
                normalized_options.append(option.model_dump())
            elif hasattr(option, 'dict'):
                # Pydantic v1 method
                normalized_options.append(option.dict())
            else:
                normalized_options.append({"id": getattr(option, "id", None), "value": getattr(option, "value", None)})
        
        return normalized_options 