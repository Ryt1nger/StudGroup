"""The production pause blocks both fresh and pre-existing student sessions."""

from studgroup.security import TelegramIdentity

pytest_plugins = ["test_schedule_api"]


def test_service_status_and_student_gate(client):
    settings = client.app.state.settings
    settings.maintenance_mode = True
    settings.bot_admin_user_id = 2
    status = client.get("/v1/service-status")
    assert status.json() == {"maintenance": True}
    assert status.headers["cache-control"] == "no-store"
    url = "/v1/schedule?start=2026-10-05&end=2026-10-11"
    for headers in ({}, {"Authorization": "Bearer valid"}, {"Authorization": "Bearer expired"}):
        response = client.get(url, headers=headers)
        assert response.status_code == 503
        assert response.json()["error"]["details"] == {"maintenance": True}
    assert client.get("/health").status_code == 200
    settings.maintenance_mode = False
    assert client.get(url, headers={"Authorization": "Bearer valid"}).status_code == 200


def test_owner_keeps_existing_session(client):
    settings = client.app.state.settings
    settings.maintenance_mode = True
    settings.bot_admin_user_id = 1
    headers = {"Authorization": "Bearer valid"}
    url = "/v1/schedule?start=2026-10-05&end=2026-10-11"
    assert client.get(url, headers=headers).status_code == 200
    assert client.get("/v1/admin/dashboard", headers=headers).status_code == 200
    assert client.get(url, headers={"Authorization": "Bearer expired"}).status_code == 503


def test_bootstrap_refuses_verified_student(client, monkeypatch):
    settings = client.app.state.settings
    settings.maintenance_mode = True
    settings.bot_admin_user_id = 2
    settings.telegram_bot_token = "test"
    monkeypatch.setattr(
        "studgroup.api.verify_init_data",
        lambda *args, **kwargs: TelegramIdentity(1, "Student", None),
    )
    response = client.post("/v1/session/bootstrap", json={"init_data": "test"})
    assert response.status_code == 503
    assert response.json()["error"]["details"]["maintenance"] is True


def test_old_signed_links_are_not_valid_in_maintenance():
    from uuid import uuid4

    from studgroup.telegram_files import _signature, configure, verify

    material = uuid4()
    expires = 4_102_444_800
    configure("test")
    old_signature = _signature(material, expires)
    try:
        configure("test", maintenance=True)
        assert not verify(material, expires, old_signature)
        assert verify(material, expires, _signature(material, expires))
    finally:
        configure("")
