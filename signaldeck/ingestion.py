"""Tail live log files across rotation and truncation with durable checkpoints, and import historical uploads."""
import hashlib
import logging
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from .parsing import parse

if TYPE_CHECKING:
    from .store import Row, Store

MAX_LINE = 32_768
READ_BYTES = 131_072
MAX_DIRECTORY_FILES = 256
WATCH_SUFFIXES = {".log", ".jsonl", ".ndjson", ".txt"}
log = logging.getLogger(__name__)


def scan(store: "Store") -> None:
    """Read new lines from every active live source; called repeatedly by the background worker."""
    sources = store.rows("SELECT * FROM sources WHERE active=1 AND mode IN ('live','demo') ORDER BY id")
    for source in sources:
        path = Path(source["path"])
        try:
            if path.is_dir():
                with os.scandir(path) as entries:
                    candidates: list[Path] = []
                    for entry in entries:
                        if len(candidates) >= MAX_DIRECTORY_FILES:
                            break
                        if not entry.is_symlink() and Path(entry.name).suffix.lower() in WATCH_SUFFIXES and entry.is_file():
                            candidates.append(Path(entry.path))
                partial = False
                for file in sorted(candidates):
                    try:
                        tail(store, source, file)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        partial = True
                set_state(store, source, "partially accessible" if partial else "monitoring")
            else:
                tail(store, source, path)
                set_state(store, source, "monitoring")
        except OSError as error:
            set_state(store, source, "waiting" if isinstance(error, FileNotFoundError) else "inaccessible")
            log.debug("Source %s: %s", source["id"], type(error).__name__)


def set_state(store: "Store", source: "Row", state: str) -> None:
    if source["state"] != state:
        store.update_source(source["id"], state=state)


def tail(store: "Store", source: "Row", path: Path) -> int:
    """Read new complete lines from one file, following rotation and truncation; returns records stored."""
    previous = store.rows("SELECT * FROM checkpoints WHERE source=? AND path=?", (source["id"], str(path)))
    checkpoint = previous[0] if previous else None
    with open_regular(path) as handle:
        stat = os.fstat(handle.fileno())
        identity = stat.st_dev, stat.st_ino
        generation = checkpoint["generation"] if checkpoint else 0
        offset, skipping = 0, 0
        if checkpoint:
            same = identity == (checkpoint["device"], checkpoint["inode"])
            if same and anchor_matches(handle, stat.st_size, checkpoint):
                offset, skipping = checkpoint["offset"], checkpoint["skipping"]
                if offset == stat.st_size:
                    return 0
            elif not same:
                if drain_rotated(store, source, path, checkpoint):
                    return 0
                generation += 1
            else:
                generation += 1
        return consume(store, source, path, handle, identity, generation, offset, skipping)[0]


def open_regular(path: Path | str) -> BinaryIO:
    from stat import S_ISREG

    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        if not S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError("Expected a regular log file")
        return os.fdopen(descriptor, "rb", buffering=0)
    except BaseException:
        os.close(descriptor)
        raise


def anchor_matches(handle: BinaryIO, size: int, checkpoint: "Row") -> bool:
    offset, anchor = checkpoint["offset"], checkpoint["anchor"]
    if size < offset:
        return False
    handle.seek(offset - len(anchor))
    return handle.read(len(anchor)) == anchor


def drain_rotated(store: "Store", source: "Row", original: Path, checkpoint: "Row") -> bool:
    identity = checkpoint["device"], checkpoint["inode"]
    with os.scandir(original.parent) as entries:
        for index, entry in enumerate(entries):
            if index >= MAX_DIRECTORY_FILES * 4:
                break
            if entry.is_symlink() or entry.inode() != identity[1] or entry.path == str(original):
                continue
            try:
                with open_regular(entry.path) as handle:
                    stat = os.fstat(handle.fileno())
                    if stat.st_dev != identity[0] or not anchor_matches(handle, stat.st_size, checkpoint):
                        continue
                    _, offset = consume(
                        store, source, original, handle, identity, checkpoint["generation"],
                        checkpoint["offset"], checkpoint["skipping"], final=True,
                    )
                    return offset < stat.st_size
            except FileNotFoundError:
                continue
    return False


def consume(store: "Store", source: "Row", path: Path, handle: BinaryIO, identity: tuple[int, int], generation: int,
            offset: int, skipping: int, *, final: bool = False) -> tuple[int, int]:
    handle.seek(offset)
    block = handle.read(READ_BYTES)
    if not block:
        return 0, offset
    entries = []
    start = 0
    observed = time.time()
    while start < len(block):
        newline = block.find(b"\n", start)
        if newline == -1 and not (final and len(block) < READ_BYTES):
            if skipping or len(block) - start > MAX_LINE:
                start, skipping = len(block), 1
            break
        end = newline if newline != -1 else len(block)
        line = block[start:end]
        if not skipping and len(line) <= MAX_LINE and line.strip():
            key = f'{source["id"]}:{identity[0]}:{identity[1]}:{generation}:{path}:{offset + start}'
            parsed = parse(line.decode("utf-8", errors="replace"), observed, source["label"] if not path.name else path.stem)
            entries.append((key, parsed))
        start, skipping = min(end + 1, len(block)), 0
    target = offset + start
    if target == offset:
        return 0, offset
    handle.seek(max(0, target - 96))
    anchor = handle.read(min(target, 96))
    checkpoint = (source["id"], str(path), *identity, generation, target, anchor, skipping)
    return store.ingest(source, entries, checkpoint), target


def ingest_history(store: "Store", name: str, content: bytes) -> dict[str, int]:
    """Import an uploaded log as a historical source; importing the same content twice adds nothing."""
    digest = hashlib.sha256(content).hexdigest()
    source = store.source(f"upload:{digest}", "historical", Path(name).name, digest)
    observed = time.time()
    entries = []
    count = 0
    for position, line in enumerate(content.split(b"\n")):
        if line.strip() and len(line) <= MAX_LINE:
            entries.append((f'historical:{digest}:{position}', parse(line.decode("utf-8", errors="replace"), observed, source["label"])))
        if len(entries) >= 512:
            count += store.ingest(source, entries)
            entries.clear()
    count += store.ingest(source, entries)
    store.update_source(source["id"], active=0, state="imported")
    return {"source_id": source["id"], "inserted": count}
