from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.routers.linkedin_discovery import QualifiedLead
from app.services import linkedin_lead_service

router = APIRouter(
    prefix="/api/csv",
    tags=["CSV Sync"],
)


class CsvSyncRequest(BaseModel):
    leads: List[QualifiedLead]


class CsvSyncResponse(BaseModel):
    synced_count: int
    csv_path: str
    message: str


class SearchCsvLead(QualifiedLead):
    generated_message: Optional[str] = None
    message_created_at: Optional[str] = None


class SearchCsvCreateRequest(BaseModel):
    timestamp: str
    leads: List[SearchCsvLead]


class SearchCsvCreateResponse(BaseModel):
    csv_path: str
    filename: str
    lead_count: int


class CsvDeleteRequest(BaseModel):
    csv_file_path: str


class CsvDeleteManyRequest(BaseModel):
    csv_file_paths: List[str]


class CsvDeleteResponse(BaseModel):
    deleted: bool
    missing: bool
    csv_path: str
    message: str


class CsvDeleteManyResponse(BaseModel):
    deleted_count: int
    missing_count: int
    errors: List[str]
    message: str


@router.post("/sync", response_model=CsvSyncResponse)
def sync_csv(request: CsvSyncRequest):
    try:
        result = linkedin_lead_service.sync_to_csv([lead.model_dump() for lead in request.leads])
    except linkedin_lead_service.CsvSyncError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))

    synced_count = result["synced_count"]
    csv_path = result["csv_path"]
    csv_name = Path(csv_path).name
    return {
        "synced_count": synced_count,
        "csv_path": csv_path,
        "message": f"{synced_count} lead{'' if synced_count == 1 else 's'} exported to {csv_name}.",
    }


@router.post("/search", response_model=SearchCsvCreateResponse)
def create_search_csv(request: SearchCsvCreateRequest):
    try:
        return linkedin_lead_service.create_search_csv(
            [lead.model_dump() for lead in request.leads],
            request.timestamp,
        )
    except linkedin_lead_service.CsvSyncError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))


@router.get("/download")
def download_csv(path: str = Query(...)):
    try:
        csv_path = linkedin_lead_service.search_csv_download_path(path)
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="CSV file not found.")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    return FileResponse(
        path=str(csv_path),
        media_type="text/csv",
        filename=csv_path.name,
    )


@router.post("/delete", response_model=CsvDeleteResponse)
def delete_csv(request: CsvDeleteRequest):
    try:
        result = linkedin_lead_service.delete_csv_file(request.csv_file_path)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except linkedin_lead_service.CsvSyncError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))

    return {
        **result,
        "message": "CSV file not found." if result["missing"] else "Search deleted successfully.",
    }


@router.post("/delete-many", response_model=CsvDeleteManyResponse)
def delete_many_csv(request: CsvDeleteManyRequest):
    result = linkedin_lead_service.delete_csv_files(request.csv_file_paths)
    deleted_count = result["deleted_count"]
    missing_count = result["missing_count"]
    return {
        **result,
        "message": f"{deleted_count} CSV file{'' if deleted_count == 1 else 's'} deleted. {missing_count} missing.",
    }
