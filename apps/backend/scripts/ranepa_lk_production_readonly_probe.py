"""Read one consented production LK account without writing StudGroup data.

Run only in an isolated worker container with the existing production env.
The PostgreSQL transaction is explicitly read-only; YDB credentials are read
and decrypted only in process memory. Output contains aggregate counts only.
"""

import argparse
import asyncio
import json
from datetime import datetime, timedelta
from time import perf_counter
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken
from ranepa_auth_readonly import inspect
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from studgroup.legal import VERSION, document_hash
from studgroup.main import Settings
from studgroup.ranepa_browser import wait_for_captcha_resolution
from studgroup.ranepa_captcha import configured_solver
from studgroup.ranepa_credential_store import CredentialStoreUnavailable, configured_store
from studgroup.ranepa_login import normalize_sdo_login
from studgroup.ranepa_rotate import solve_rotating_halves
from studgroup.ranepa_schedule import group_code, normalized
from studgroup.ranepa_worker import create_worker_engine


async def credentials(settings: Settings, code: str):
    engine = create_worker_engine(settings)
    try:
        async with AsyncSession(engine) as db:
            if db.get_bind().dialect.name != "postgresql":
                raise RuntimeError("postgres_required")
            await db.execute(text("SET TRANSACTION READ ONLY"))
            # Use only columns present in production revision 0071. Importing
            # ORM entities from the candidate revision would select 0072
            # columns before the migration is intentionally applied.
            candidates = (
                await db.execute(
                    text(
                        """
                        SELECT m.user_id, g.id AS group_id, g.academic_group_code,
                               g.first_week_anchor, up.sdu_credential_id
                        FROM memberships AS m
                        JOIN groups AS g ON g.id = m.group_id
                        JOIN user_profiles AS up ON up.user_id = m.user_id
                        JOIN LATERAL (
                            SELECT action, document_version, document_sha256
                            FROM legal_consent_events
                            WHERE user_id = m.user_id AND purpose = 'sdo'
                            ORDER BY created_at DESC, id DESC
                            LIMIT 1
                        ) AS consent ON TRUE
                        WHERE m.status = 'active'
                          AND g.status = 'active'
                          AND g.academic_group_code IS NOT NULL
                          AND up.sdu_credential_id IS NOT NULL
                          AND consent.action IN ('grant', 'accept')
                          AND consent.document_version = :version
                          AND consent.document_sha256 = :sha256
                        """
                    ),
                    {"version": VERSION, "sha256": document_hash("sdo", settings)},
                )
            ).mappings()
            matches = [
                row
                for row in candidates
                if normalized(row["academic_group_code"]) == normalized(code)
            ]
            if not matches:
                raise RuntimeError("no_consented_account")
            candidate = min(matches, key=lambda row: str(row["user_id"]))
            credential_id = candidate["sdu_credential_id"]
            anchor = candidate["first_week_anchor"]
            await db.rollback()
    finally:
        await engine.dispose()
    if credential_id is None:
        raise RuntimeError("credentials_missing")
    store = configured_store(settings)
    if store is None:
        raise RuntimeError("credential_store_unavailable")
    try:
        record = await store.get(credential_id)
    except CredentialStoreUnavailable:
        raise RuntimeError("credential_store_unavailable") from None
    if record is None:
        raise RuntimeError("credentials_missing")
    stored_login, encrypted_password, key_version = record
    if key_version != "v1":
        raise RuntimeError("credential_key_version_unsupported")
    secret = settings.profile_encryption_key.get_secret_value()
    try:
        login = normalize_sdo_login(stored_login)
        password = Fernet(secret.encode()).decrypt(encrypted_password.encode()).decode()
    except (InvalidToken, UnicodeDecodeError, ValueError):
        raise RuntimeError("credentials_unreadable") from None
    if not login or not password:
        raise RuntimeError("credentials_unreadable")
    return login, password, anchor, len(matches)


async def run(args) -> dict:
    settings = Settings()
    code = group_code(args.group_code)
    login, password, anchor, candidate_count = await credentials(settings, code)
    solver = configured_solver(settings) if args.solve_captcha_once else None
    captcha = {
        "seen": False,
        "attempted": False,
        "submitted": False,
        "resolution": None,
    }

    async def solve_once(page):
        captcha["seen"] = True
        if captcha["attempted"] or solver is None:
            return False
        captcha["attempted"] = True
        submitted = await solve_rotating_halves(
            page, solver, timeout_seconds=settings.ranepa_captcha_timeout_seconds
        )
        captcha["submitted"] = submitted
        if submitted:
            captcha["resolution"] = await wait_for_captcha_resolution(page)
        return submitted

    today = datetime.now(ZoneInfo("Europe/Moscow")).date()
    monday = today - timedelta(days=today.weekday())
    started = perf_counter()
    result = await inspect(
        login,
        password,
        code,
        monday,
        False,
        not args.week_only,
        args.sdo,
        False,
        True,
        False,
        solve_captcha=solve_once,
    )
    result.update(
        {
            "elapsed_seconds": round(perf_counter() - started, 1),
            "candidate_count": candidate_count,
            "first_week_anchor_configured": anchor is not None,
            "captcha_provider_configured": solver is not None,
            "captcha_seen": captcha["seen"],
            "captcha_attempted": captcha["attempted"],
            "captcha_submitted": captcha["submitted"],
            "captcha_resolution": captcha["resolution"],
            "production_database_writes": False,
        }
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--group-code", required=True)
    parser.add_argument("--sdo", action="store_true")
    parser.add_argument("--week-only", action="store_true")
    parser.add_argument("--solve-captcha-once", action="store_true")
    args = parser.parse_args()
    try:
        result = asyncio.run(run(args))
    except RuntimeError as error:
        result = {"status": str(error), "production_database_writes": False}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
