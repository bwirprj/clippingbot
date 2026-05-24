from fastapi import APIRouter

from app import schemas
from app.services.storage import calculate_storage_usage


router = APIRouter()


@router.get("/storage/usage", response_model=schemas.StorageUsage)
def storage_usage() -> schemas.StorageUsage:
    return schemas.StorageUsage(**calculate_storage_usage())

