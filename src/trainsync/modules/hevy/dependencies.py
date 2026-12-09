"""FastAPI dependency for the API process's shared `HevyClient`."""

from typing import Annotated

from fastapi import Depends, Request

from trainsync.integrations.hevy.client import HevyClient


def get_hevy_client(request: Request) -> HevyClient:
    client: HevyClient = request.app.state.hevy
    return client


HevyDep = Annotated[HevyClient, Depends(get_hevy_client)]
