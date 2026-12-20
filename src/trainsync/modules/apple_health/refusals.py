"""How a route of an import refuses (P9.3): `ImportRefusalOut`, a fixed code beside the text of
every other answer's `detail`, and what the code needs beside it."""

from collections.abc import Callable, Coroutine

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from trainsync.core.logging import get_logger
from trainsync.modules.apple_health.import_schemas import ImportRefusalOut

log = get_logger(__name__)


class ImportRefusedError(Exception):
    """A refusal of a route of an import: its status, its body and its headers."""

    def __init__(
        self, status: int, refusal: ImportRefusalOut, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(refusal.code.value)
        self.status = status
        self.refusal = refusal
        self.headers = headers


class ImportRoute(APIRoute):
    """Answers an `ImportRefusedError`, also of a dependency, with its body; the fields that do
    not belong to its code are left out, not sent as null. Each refusal is a line of its own: a
    caller's mistake, not a fault (`info`)."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[object, object, Response]]:
        handler = super().get_route_handler()

        async def refusing(request: Request) -> Response:
            try:
                return await handler(request)
            except ImportRefusedError as refused:
                log.info(
                    "health_import_refused",
                    status=refused.status,
                    code=refused.refusal.code.value,
                )
                return JSONResponse(
                    refused.refusal.model_dump(mode="json", exclude_none=True),
                    status_code=refused.status,
                    headers=refused.headers,
                )

        return refusing
