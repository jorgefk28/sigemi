"""Smoke test for the API application factory."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def test_health_endpoint() -> None:
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["app"] == "SIGEMI"


def test_method_mismatch_answers_spanish_detail() -> None:
    """Every 4xx body is Spanish user-facing copy, including router-level 405s."""
    client = TestClient(app)
    response = client.post("/health")

    assert response.status_code == 405
    assert response.json() == {"detail": "Método no permitido"}


def test_unknown_route_answers_spanish_detail() -> None:
    """The framework's default 404 is English; the contract is Spanish."""
    client = TestClient(app)
    response = client.get("/api/v1/no-existe")

    assert response.status_code == 404
    assert response.json() == {"detail": "Ruta no encontrada"}
