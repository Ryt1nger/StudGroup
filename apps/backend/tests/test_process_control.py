"""Desired process state is durable, restricted and not a startup acknowledgement."""

pytest_plugins = ["test_schedule_api"]

OWNER = {"Authorization": "Bearer valid"}
ROOT = "/v1/admin/processes"


def test_process_controls_owner_only(client):
    assert client.get(ROOT).status_code == 401
    assert client.post(f"{ROOT}/sdo/enable", headers=OWNER).status_code == 403
    client.app.state.settings.bot_admin_user_id = 1
    assert client.get(ROOT, headers=OWNER).status_code == 200
    assert client.post(f"{ROOT}/shell/enable", headers=OWNER).status_code == 422
    assert client.post(f"{ROOT}/sdo/exec", headers=OWNER).status_code == 422


def test_process_request_persists_without_claiming_runtime_success(client):
    client.app.state.settings.bot_admin_user_id = 1
    first = client.post(f"{ROOT}/sdo/enable", headers=OWNER)
    assert first.status_code == 202
    body = first.json()
    assert body["enabled"] is True
    assert body["pending"] is True
    assert body["status"] == "unknown"
    assert body["heartbeat_at"] is None
    generation = body["generation"]
    again = client.post(f"{ROOT}/sdo/enable", headers=OWNER).json()
    assert again["generation"] == generation
    restart = client.post(f"{ROOT}/sdo/restart", headers=OWNER).json()
    assert restart["generation"] == generation + 1
    disabled = client.post(f"{ROOT}/sdo/disable", headers=OWNER).json()
    assert disabled["enabled"] is False
    assert disabled["generation"] == generation + 2
    rows = client.get(ROOT, headers=OWNER).json()["processes"]
    assert next(row for row in rows if row["name"] == "sdo") == disabled


def test_public_and_lms_modes_are_independent_owner_controls(client):
    settings = client.app.state.settings
    settings.bot_admin_user_id = 1
    settings.ranepa_public_scan_enabled = False
    settings.ranepa_lms_enrichment_enabled = True
    assert client.post(f"{ROOT}/ranepa_public/enable").status_code == 401
    assert client.post(f"{ROOT}/ranepa_public/enable", headers=OWNER).status_code == 202
    assert client.post(f"{ROOT}/ranepa_lms/disable", headers=OWNER).status_code == 202
    assert client.post(f"{ROOT}/ranepa_public/restart", headers=OWNER).status_code == 422
    rows = {
        row["name"]: row for row in client.get(ROOT, headers=OWNER).json()["processes"]
    }
    assert rows["ranepa_public"]["effective_enabled"] is True
    assert rows["ranepa_lms"]["effective_enabled"] is False
    assert rows["sdo"]["effective_enabled"] == settings.ranepa_crawl_enabled
    assert rows["ranepa_public"]["pending"]
    assert settings.ranepa_public_scan_enabled is False
    assert settings.ranepa_lms_enrichment_enabled is True
