"""Static web interface route."""
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter()


@router.get("/", include_in_schema=False)
def home() -> FileResponse:
    return FileResponse(Path(__file__).parents[1] / "static" / "index.html")
