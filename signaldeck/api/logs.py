"""Log search with keyset pagination."""
from fastapi import APIRouter, Depends, HTTPException, Query

from .deps import Services, services
from .schemas import Mode

router = APIRouter(prefix="/api")


@router.get("/logs")
def events(mode: Mode = "all", start: float = Query(0, ge=0), end: float | None = Query(None, gt=0),
           severity: str = Query("", max_length=20), service: str = Query("", max_length=120),
           q: str = Query("", max_length=160), verdict: str = Query("", max_length=30),
           limit: int = Query(100, ge=1, le=200), before: str = Query("", max_length=60),
           app: Services = Depends(services)):
    cursor = None
    if before:
        try:
            ts, event_id = before.split(",")
            cursor = float(ts), int(event_id)
        except ValueError:
            raise HTTPException(422, "Invalid log page cursor.") from None
    return app.store.events(mode, start, end, severity, service, q, verdict, limit, cursor)
