"""Native Android API: profile/subscription and owned-session management."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from .. import access, mobile_auth, notify
from ..auth import client_ip, tg_user
from ..db import get_db
from ..models import Device, now
from . import android_links
from .app_api import current_user, location_cards, profile_out


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def private_handler(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                # Pydantic normally echoes invalid input, including tokens, into
                # its 422 body. Do not reflect verifier/refresh/Authorization.
                raise HTTPException(422, "invalid_request") from None

        return private_handler


router = APIRouter(prefix="/api/mobile", tags=["native app"], route_class=PrivateRoute)
protected = APIRouter(route_class=PrivateRoute, dependencies=[Depends(mobile_auth.ensure_enabled)])
recovery_router = APIRouter(prefix="/api/app/mobile", tags=["native sessions"], route_class=PrivateRoute)


@router.get("/config")
def configuration():
    """Public version/readiness discovery, including when native login is disabled."""
    return mobile_auth.configuration()


class PrivateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class StartBody(PrivateBody):
    code_challenge: str = Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$", repr=False)
    code_challenge_method: Literal["S256"]
    installation_id: str = Field(min_length=36, max_length=36, repr=False)
    device_name: str = Field(default="FURAI Android", min_length=1, max_length=64)


class ProofBody(PrivateBody):
    login_id: str = Field(min_length=32, max_length=32, pattern=r"^[A-Za-z0-9_-]+$", repr=False)
    code_verifier: str = Field(min_length=43, max_length=128, pattern=r"^[A-Za-z0-9._~-]+$", repr=False)


class RefreshBody(PrivateBody):
    refresh_token: str = Field(min_length=1, max_length=128, repr=False)


def _budget(db: Session, request: Request, scope: str, per_ip: int, total: int) -> None:
    # Count the shared budget first so rotating source addresses cannot grow the
    # per-address table without a bound. Proxy trust follows the existing shop.
    mobile_auth.rate_limit(db, scope + ":all", "all", total)
    mobile_auth.rate_limit(db, scope + ":ip", client_ip(request), per_ip)


def principal(authorization: str = Header(default=""), db: Session = Depends(get_db)) -> mobile_auth.Principal:
    return mobile_auth.authenticate(db, authorization)


@protected.post("/auth/start")
def start(body: StartBody, request: Request, db: Session = Depends(get_db)):
    _budget(db, request, "start", 6, 120)
    try:
        installation_id = str(UUID(body.installation_id))
    except ValueError:
        raise HTTPException(422, "invalid_installation_id") from None
    return mobile_auth.create_login(db, code_challenge=body.code_challenge,
                                    installation_id=installation_id, device_name=body.device_name,
                                    bot_username=notify.username())


@protected.post("/auth/exchange")
def exchange(body: ProofBody, request: Request, db: Session = Depends(get_db)):
    _budget(db, request, "exchange", 120, 6000)
    result, status = mobile_auth.exchange(db, body.login_id, body.code_verifier)
    return JSONResponse(result, status_code=status)


@protected.post("/auth/cancel")
def cancel(body: ProofBody, request: Request, db: Session = Depends(get_db)):
    _budget(db, request, "cancel", 30, 600)
    mobile_auth.cancel_login(db, body.login_id, body.code_verifier)
    return {"ok": True}


@protected.post("/auth/refresh")
def refresh(body: RefreshBody, request: Request, db: Session = Depends(get_db)):
    _budget(db, request, "refresh", 60, 3000)
    return mobile_auth.refresh(db, body.refresh_token)


@protected.post("/auth/logout")
def logout(body: RefreshBody, request: Request, db: Session = Depends(get_db)):
    _budget(db, request, "logout", 60, 3000)
    mobile_auth.logout(db, body.refresh_token)
    return {"ok": True}


@protected.get("/me")
def me(who: mobile_auth.Principal = Depends(principal), db: Session = Depends(get_db),
       x_furai_profile: str = Header(default="")):
    # This hint only narrows an authenticated response. It cannot select a user,
    # change access, or provide a subscription. Unknown values preserve the full API.
    vpn_only = x_furai_profile == "vpn"
    result = profile_out(db, who.user, vpn_only=vpn_only)
    # Never export the permanent /sub/<token> capability from a revocable session.
    result.pop("sub_url", None)
    if vpn_only:
        return result
    result["subscription_path"] = "/api/mobile/subscription"
    result["bot_username"] = notify.cached_username()
    result["furai_android"] = android_links.enabled()
    # Use the same pool and availability rules as the shop. Never send the
    # panel addresses, endpoints, HWID or another pool's suggested location.
    ids = result["location_ids"]
    visible = set(ids) if ids is not None else None
    rows = [s for s in access.servers(db) if (visible is None or s.id in visible)
            and (not s.bypass or access.bypass_left(who.user))]
    result["locations"] = location_cards(db, rows)
    result["server_time"] = now()
    result["current_device_id"] = db.query(Device.id).filter_by(
        user_id=who.user.id, hwid=who.session.device_hwid).scalar()
    return result


@protected.get("/subscription")
def subscription(who: mobile_auth.Principal = Depends(principal), db: Session = Depends(get_db)):
    # The client cannot switch its counted HWID with an arbitrary request header.
    # This is an installation label, not hardware attestation or a VPN credential.
    headers = {"x-hwid": who.session.device_hwid, "x-device-model": who.session.device_name,
               "x-device-os": "Android", "user-agent": "FURAI-Android"}
    try:
        body, result_headers = access.subscription(db, who.user, headers)
    except access.Unavailable:
        return PlainTextResponse("panels unavailable, try later", status_code=503,
                                 headers={"Retry-After": "300", "Cache-Control": "no-store"})
    return PlainTextResponse(body, headers=result_headers)


@protected.get("/sessions")
def sessions(who: mobile_auth.Principal = Depends(principal), db: Session = Depends(get_db)):
    return mobile_auth.sessions(db, who.user.id, who.session.id)


@protected.delete("/sessions/{session_id}")
def revoke_session(session_id: str, who: mobile_auth.Principal = Depends(principal), db: Session = Depends(get_db)):
    mobile_auth.revoke_session(db, who.user.id, session_id)
    return {"ok": True}


@protected.delete("/sessions")
def revoke_all(who: mobile_auth.Principal = Depends(principal), db: Session = Depends(get_db)):
    # The owner's authenticated identity is the only selector, including current.
    return {"ok": True, "revoked": mobile_auth.revoke_all(db, who.user.id)}


# Recovery via the existing signed Mini App identity remains available even when
# MOBILE_AUTH_ENABLED is switched off. It cannot issue or approve a native login.
@recovery_router.get("/sessions")
def recovery_sessions(tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    return mobile_auth.recovery_sessions(db, current_user(db, tg).id)


@recovery_router.delete("/sessions/{session_id}")
def recovery_revoke(session_id: str, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    mobile_auth.revoke_session(db, current_user(db, tg).id, session_id)
    return {"ok": True}


@recovery_router.delete("/sessions")
def recovery_revoke_all(tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    return {"ok": True, "revoked": mobile_auth.revoke_all(db, current_user(db, tg).id)}


router.include_router(protected)
