"""Check the legacy mount without loading application services."""

from fastapi import FastAPI

from studgroup.onboarding import router


def test_retired_wizard_exposes_no_operations():
    app = FastAPI()
    app.include_router(router)
    assert not router.routes
    assert not app.openapi()["paths"]
