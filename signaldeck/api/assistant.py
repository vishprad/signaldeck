"""Evidence-first troubleshooting assistant."""
import logging
import sqlite3

from fastapi import APIRouter, Depends, HTTPException

from .deps import Services, services
from .schemas import AssistantInput

router = APIRouter(prefix="/api")
log = logging.getLogger(__name__)


@router.post("/assistant")
def ask(body: AssistantInput, app: Services = Depends(services)):
    try:
        return app.investigator.ask(body.question, body.incident_id, body.mode)
    except sqlite3.OperationalError as error:
        log.warning("Assistant query interrupted: %s", error)
        raise HTTPException(503, "The query exceeded its time limit or the local database is busy.") from error
