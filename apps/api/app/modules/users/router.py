"""Staff management within an organization (invite, list, update roles, disable)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import set_tenant
from app.core.deps import CurrentUser, CurrentUserDep, DbSession, TenantSession, require
from app.core.email import send_email
from app.core.errors import AppError, Conflict, NotFound
from app.core.permissions import ASSIGNABLE_ROLES, SYSTEM_ROLES
from app.core.security import unusable_password_hash
from app.modules.audit.service import audit
from app.modules.auth.service import create_invite_token, revoke_all_sessions
from app.modules.billing import service as billing
from app.modules.users.models import Doctor, Role, User, UserRole
from app.storage.objects import get_decrypted, put_encrypted

router = APIRouter(tags=["users"])

RoleKey = Literal["org_admin", "doctor", "nurse", "receptionist"]
Manager = Annotated[CurrentUser, Depends(require("user:manage"))]


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    status: str
    roles: list[str]
    last_login_at: datetime | None
    created_at: datetime


class InviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    roles: list[RoleKey] = Field(min_length=1, max_length=4)
    registration_number: str | None = Field(default=None, max_length=64)


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    roles: list[RoleKey] | None = Field(default=None, min_length=1, max_length=4)


class RoleOut(BaseModel):
    key: str
    name: str
    permissions: list[str]


async def _roles_of(session: AsyncSession, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    rows = (
        await session.execute(
            select(UserRole.user_id, Role.key)
            .join(Role, Role.id == UserRole.role_id)
            .where(UserRole.user_id.in_(user_ids))
        )
    ).all()
    out: dict[uuid.UUID, list[str]] = {uid: [] for uid in user_ids}
    for uid, key in rows:
        out[uid].append(key)
    return {k: sorted(v) for k, v in out.items()}


async def _get_org_user(session: AsyncSession, manager: CurrentUser, user_id: uuid.UUID) -> User:
    user = await session.get(User, user_id)
    if user is None or user.organization_id != manager.org_id or user.deleted_at is not None:
        raise NotFound()
    return user


def _to_out(user: User, roles: list[str]) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        roles=roles,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
    )


async def _set_roles(session: AsyncSession, user: User, roles: list[str]) -> None:
    role_ids = dict(
        (
            await session.execute(
                select(Role.key, Role.id).where(Role.key.in_(roles), Role.organization_id.is_(None))
            )
        ).all()
    )
    await session.execute(delete(UserRole).where(UserRole.user_id == user.id))
    for key in sorted(set(roles)):
        session.add(UserRole(user_id=user.id, role_id=role_ids[key], organization_id=user.organization_id))
    if "doctor" in roles:
        await set_tenant(session, user.organization_id)
        existing = (
            await session.execute(select(Doctor).where(Doctor.user_id == user.id))
        ).scalar_one_or_none()
        if existing is None:
            session.add(Doctor(organization_id=user.organization_id, user_id=user.id))
    await session.flush()


@router.get("/roles", response_model=list[RoleOut])
async def list_roles(_: Manager) -> list[RoleOut]:
    return [
        RoleOut(key=k, name=SYSTEM_ROLES[k][0], permissions=sorted(SYSTEM_ROLES[k][1]))
        for k in ASSIGNABLE_ROLES
    ]


@router.get("/users", response_model=list[UserOut])
async def list_users(manager: Manager, session: DbSession) -> list[UserOut]:
    users = (
        (
            await session.execute(
                select(User)
                .where(User.organization_id == manager.org_id, User.deleted_at.is_(None))
                .order_by(User.full_name)
            )
        )
        .scalars()
        .all()
    )
    roles = await _roles_of(session, [u.id for u in users])
    return [_to_out(u, roles[u.id]) for u in users]


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def invite_user(data: InviteRequest, request: Request, manager: Manager, session: DbSession) -> UserOut:
    if (await session.execute(select(User.id).where(User.email == str(data.email)))).first():
        raise Conflict("A user with this email address already exists.")
    assert manager.org_id is not None
    await set_tenant(session, manager.org_id)
    await billing.ensure_limit(session, manager.org_id, "staff_seats", adding=1)
    if "doctor" in data.roles:
        await billing.ensure_limit(session, manager.org_id, "doctor_seats", adding=1)
    user = User(
        organization_id=manager.org_id,
        email=str(data.email),
        full_name=data.full_name,
        password_hash=unusable_password_hash(),
        status="invited",
    )
    session.add(user)
    await session.flush()
    await _set_roles(session, user, list(data.roles))
    if "doctor" in data.roles and data.registration_number:
        doctor = (await session.execute(select(Doctor).where(Doctor.user_id == user.id))).scalar_one()
        doctor.registration_number = data.registration_number
    raw = await create_invite_token(session, user.id)
    await audit(
        session,
        request=request,
        action="user.invite",
        organization_id=manager.org_id,
        actor_user_id=manager.id,
        resource_type="user",
        resource_id=user.id,
        metadata={"roles": sorted(data.roles)},
    )
    link = f"{get_settings().app_base_url.rstrip('/')}/accept-invite?token={raw}"
    await send_email(
        user.email,
        "You have been invited to AI Clinical Copilot",
        f"{manager.full_name} invited you to join their organization.\n\n"
        f"Set your password to get started (link valid for 72 hours):\n{link}",
    )
    return _to_out(user, sorted(set(data.roles)))


@router.get("/users/{user_id}", response_model=UserOut)
async def get_user(user_id: uuid.UUID, manager: Manager, session: DbSession) -> UserOut:
    user = await _get_org_user(session, manager, user_id)
    return _to_out(user, (await _roles_of(session, [user.id]))[user.id])


@router.put("/users/{user_id}", response_model=UserOut)
async def update_user(
    user_id: uuid.UUID, data: UserUpdate, request: Request, manager: Manager, session: DbSession
) -> UserOut:
    user = await _get_org_user(session, manager, user_id)
    if data.full_name:
        user.full_name = data.full_name
    if data.roles is not None:
        if user.id == manager.id and "org_admin" not in data.roles:
            raise AppError("You cannot remove your own administrator role.")
        await _set_roles(session, user, list(data.roles))
    await audit(
        session,
        request=request,
        action="user.update",
        organization_id=manager.org_id,
        actor_user_id=manager.id,
        resource_type="user",
        resource_id=user.id,
        metadata={"fields": sorted(data.model_dump(exclude_none=True))},
    )
    return _to_out(user, (await _roles_of(session, [user.id]))[user.id])


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def disable_user(
    user_id: uuid.UUID, request: Request, manager: Manager, session: DbSession
) -> Response:
    user = await _get_org_user(session, manager, user_id)
    if user.id == manager.id:
        raise AppError("You cannot disable your own account.")
    user.status = "disabled"
    await revoke_all_sessions(session, user.id, "user_disabled")
    await audit(
        session,
        request=request,
        action="user.disable",
        organization_id=manager.org_id,
        actor_user_id=manager.id,
        resource_type="user",
        resource_id=user.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- the signed-in doctor's own profile and signature (Phase 4: prescriptions) ---------------------------

MAX_SIGNATURE_BYTES = 300 * 1024
_SIGNATURE_TYPES = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}


class DoctorProfileOut(BaseModel):
    registration_number: str | None
    registration_council: str | None
    specialization: str | None
    qualifications: str | None
    has_signature: bool


class DoctorProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    registration_number: str | None = Field(default=None, max_length=64)
    registration_council: str | None = Field(default=None, max_length=200)
    specialization: str | None = Field(default=None, max_length=200)
    qualifications: str | None = Field(default=None, max_length=300)


async def _own_doctor(session: AsyncSession, user: CurrentUser) -> Doctor:
    doctor = (
        await session.execute(
            select(Doctor).where(Doctor.user_id == user.id, Doctor.organization_id == user.org_id)
        )
    ).scalar_one_or_none()
    if doctor is None:
        raise NotFound("You do not have a doctor profile.")
    return doctor


def _profile_out(d: Doctor) -> DoctorProfileOut:
    return DoctorProfileOut(
        registration_number=d.registration_number,
        registration_council=d.registration_council,
        specialization=d.specialization,
        qualifications=d.qualifications,
        has_signature=bool(d.signature_storage_key),
    )


@router.get("/users/me/doctor-profile", response_model=DoctorProfileOut)
async def get_doctor_profile(user: CurrentUserDep, session: TenantSession) -> DoctorProfileOut:
    return _profile_out(await _own_doctor(session, user))


@router.put("/users/me/doctor-profile", response_model=DoctorProfileOut)
async def update_doctor_profile(
    data: DoctorProfileIn, request: Request, user: CurrentUserDep, session: TenantSession
) -> DoctorProfileOut:
    doctor = await _own_doctor(session, user)
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(doctor, key, value or None)
    await audit(
        session,
        request=request,
        action="doctor.profile_update",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="doctor",
        resource_id=doctor.id,
        metadata={"fields": sorted(data.model_dump(exclude_unset=True))},
    )
    return _profile_out(doctor)


@router.put("/users/me/signature", response_model=DoctorProfileOut)
async def upload_signature(
    request: Request,
    user: CurrentUserDep,
    session: TenantSession,
    file: Annotated[UploadFile, File(description="Signature image: PNG or JPEG, up to 300 KB")],
) -> DoctorProfileOut:
    """Stored encrypted; printed only on prescriptions the doctor signs."""
    doctor = await _own_doctor(session, user)
    mime = (file.content_type or "").split(";")[0].lower()
    data = await file.read(MAX_SIGNATURE_BYTES + 1)
    if mime not in _SIGNATURE_TYPES or not data.startswith(_SIGNATURE_TYPES[mime]):
        raise AppError("Upload the signature as a PNG or JPEG image.")
    if len(data) > MAX_SIGNATURE_BYTES:
        raise AppError("The signature image is too large (300 KB maximum).")
    stored = await put_encrypted(user.org_id, "signatures", data)
    doctor.signature_storage_key, doctor.signature_wrapped_key, doctor.signature_mime = (
        stored.key,
        stored.wrapped_key,
        mime,
    )
    await audit(
        session,
        request=request,
        action="doctor.signature_upload",
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="doctor",
        resource_id=doctor.id,
    )
    return _profile_out(doctor)


@router.get("/users/me/signature", response_class=Response, responses={200: {"content": {"image/png": {}}}})
async def get_signature(user: CurrentUserDep, session: TenantSession) -> Response:
    doctor = await _own_doctor(session, user)
    if not doctor.signature_storage_key or not doctor.signature_wrapped_key:
        raise NotFound("No signature uploaded yet.")
    data = await get_decrypted(doctor.signature_storage_key, doctor.signature_wrapped_key)
    return Response(
        content=data, media_type=doctor.signature_mime or "image/png", headers={"Cache-Control": "no-store"}
    )
