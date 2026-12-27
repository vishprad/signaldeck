"""Shared services for the routers, created once per app in create_app()."""
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, Request

from ..assistant import Investigator
from ..demo import Demo, Replay
from ..retrieval import LocalModel, Retrieval
from ..store import Store


@dataclass(frozen=True)
class Services:
    directory: Path
    store: Store
    model: LocalModel
    retrieval: Retrieval
    demo: Demo
    replay: Replay
    investigator: Investigator
    public: bool = False  # Hosted public demo: no access to the server's files.


def services(request: Request) -> Services:
    return request.app.state.services


def private_only(request: Request) -> None:
    """Refuse routes that read the server's files or uploads when running as a public demo."""
    if request.app.state.services.public:
        raise HTTPException(403, "Adding log sources is turned off in the public demo. Run SignalDeck locally to use your own logs.")
