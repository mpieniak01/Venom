"""One fixed-file Studio pilot with a receipt in the same atomic publication."""

import os
import stat
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Annotated, Iterator
from uuid import UUID, uuid4

from pydantic import UUID4, BaseModel, ConfigDict, Field

from venom_core.api.schemas.studio_operation_simulation import (
    SimulatedValue,
    StudioSimulationOperation,
)

_ENTRY = "ST-01.json"
_LIMIT = 4096


class PilotEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    simulation_id: UUID4
    operation_id: UUID4
    revision: Annotated[int, Field(strict=True, ge=1)]
    before: SimulatedValue
    value: SimulatedValue
    receipt_id: UUID4


class StudioOperationFilePilot:
    """Publish a fixed entry exactly once; the entry is also its receipt."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    @contextmanager
    def _open_directory(self) -> Iterator[int]:
        fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            yield fd
        finally:
            os.close(fd)

    def read(self) -> PilotEntry | None:
        try:
            with self._open_directory() as directory:
                fd = os.open(
                    _ENTRY,
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                    dir_fd=directory,
                )
                with os.fdopen(fd, "rb") as stream:
                    state = os.fstat(stream.fileno())
                    if not stat.S_ISREG(state.st_mode) or state.st_size > _LIMIT:
                        raise OSError("studio_file_pilot_invalid_entry")
                    result = PilotEntry.model_validate_json(stream.read(_LIMIT + 1))
                # A read may follow a process interruption just after publication.
                # Only present the receipt once the directory entry is synced.
                os.fsync(directory)
                return result
        except FileNotFoundError:
            return None

    def execute(self, simulation: UUID, operation: StudioSimulationOperation) -> None:
        entry = PilotEntry(
            simulation_id=simulation,
            operation_id=operation.id,
            revision=operation.revision,
            before=operation.before,
            value=operation.value,
            receipt_id=uuid4(),
        )
        temporary = ".ST-01-" + uuid4().hex
        self.directory.mkdir(mode=0o700, exist_ok=True)
        with self._open_directory() as directory:
            # The runtime root exists before the proposal is stored.
            parent = os.open(self.directory.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=directory,
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    stream.write(entry.model_dump_json() + "\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                # Atomic create without replacement, including across processes.
                os.link(temporary, _ENTRY, src_dir_fd=directory, dst_dir_fd=directory)
                os.fsync(directory)
            finally:
                with suppress(OSError):
                    os.unlink(temporary, dir_fd=directory)
