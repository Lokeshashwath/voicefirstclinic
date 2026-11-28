"""Organization administration API (Phase 6.2). Changes are audited; so are reads of the audit log."""

from __future__ import annotations

import re
import secrets
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, delete, func, or_, select

from app.core.db import utcnow
from app.core.deps import CurrentUser, CurrentUserDep, TenantSession, require
from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.core.permissions import ASSIGNABLE_ROLES, PERMISSIONS
from app.modules.admin.models import NotePhraseTemplate
from app.modules.audit.models import AuditLog
from app.modules.audit.service import audit
from app.modules.auth.models import AuthSession
from app.modules.auth.service import revoke_all_sessions
from app.modules.billing.service import require_feature
from app.modules.organizations.models import Department
from app.modules.users.models import Permission, Role, RolePermission, User, UserRole

router = APIRouter(tags=["administration"])
OrgManager = Annotated[CurrentUser, Depends(require("org:manage"))]
UserManager = Annotated[CurrentUser, Depends(require("user:manage"))]
AuditReader = Annotated[CurrentUser, Depends(require("audit:read"))]
Reader = Annotated[CurrentUser, Depends(require("patient:read"))]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --- departments ---------------------------------------------------------------------------------------


class DepartmentIn(Strict):
    name: str = Field(min_length=2, max_length=200)
    code: str | None = Field(default=None, max_length=50)
    parent_id: uuid.UUID | None = None


class DepartmentOut(BaseModel):
    id: uuid.UUID
    name: str
    code: str | None
    parent_id: uuid.UUID | None
    members: int


async def _department(session: TenantSession, org_id: uuid.UUID, dept_id: uuid.UUID) -> Department:
    d = (
        await session.execute(
            select(Department).where(
                Department.organization_id == org_id,
                Department.id == dept_id,
                Department.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if d is None:
        raise NotFound("Department not found")
    return d


@router.get("/departments", response_model=list[DepartmentOut])
async def list_departments(user: CurrentUserDep, session: TenantSession) -> list[DepartmentOut]:
    rows = (
        await session.execute(
            select(Department, func.count(func.distinct(UserRole.user_id)))
            .outerjoin(UserRole, UserRole.department_id == Department.id)
            .where(Department.organization_id == user.org_id, Department.deleted_at.is_(None))
            .group_by(Department.id)
            .order_by(Department.name)
        )
    ).all()
    return [
        DepartmentOut(id=d.id, name=d.name, code=d.code, parent_id=d.parent_id, members=n) for d, n in rows
    ]


@router.post(
    "/departments",
    response_model=DepartmentOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_feature("departments"))],
)
async def create_department(
    data: DepartmentIn, request: Request, user: OrgManager, session: TenantSession
) -> DepartmentOut:
    if data.parent_id:
        await _department(session, user.org_id, data.parent_id)
    d = Department(organization_id=user.org_id, name=data.name, code=data.code, parent_id=data.parent_id)
    session.add(d)
    await session.flush()
    await audit(
        session,
        action="department.create",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="department",
        resource_id=d.id,
    )
    return DepartmentOut(id=d.id, name=d.name, code=d.code, parent_id=d.parent_id, members=0)


@router.patch("/departments/{dept_id}", response_model=DepartmentOut)
async def update_department(
    dept_id: uuid.UUID, data: DepartmentIn, request: Request, user: OrgManager, session: TenantSession
) -> DepartmentOut:
    d = await _department(session, user.org_id, dept_id)
    if data.parent_id == d.id:
        raise AppError("A department cannot be its own parent.")
    if data.parent_id:
        await _department(session, user.org_id, data.parent_id)
    d.name, d.code, d.parent_id = data.name, data.code, data.parent_id
    await audit(
        session,
        action="department.update",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="department",
        resource_id=d.id,
    )
    return DepartmentOut(id=d.id, name=d.name, code=d.code, parent_id=d.parent_id, members=0)


@router.delete("/departments/{dept_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_department(
    dept_id: uuid.UUID, request: Request, user: OrgManager, session: TenantSession
) -> Response:
    d = await _department(session, user.org_id, dept_id)
    members = (
        await session.execute(
            select(func.count()).select_from(UserRole).where(UserRole.department_id == d.id)
        )
    ).scalar_one()
    if members:
        raise Conflict("Move the department's staff to another department first.")
    d.deleted_at = utcnow()  # soft delete: past consultations keep their department
    await audit(
        session,
        action="department.delete",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="department",
        resource_id=d.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- roles and permissions -------------------------------------------------------------------------------


class PermissionOut(BaseModel):
    key: str
    description: str


class OrgRoleOut(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    is_system: bool
    permissions: list[str]
    members: int


class CustomRoleIn(Strict):
    name: str = Field(min_length=2, max_length=100)
    permissions: list[str] = Field(min_length=1, max_length=len(PERMISSIONS))


@router.get("/permissions", response_model=list[PermissionOut])
async def list_permissions(user: UserManager) -> list[PermissionOut]:
    del user
    return [PermissionOut(key=k, description=v) for k, v in PERMISSIONS.items()]


async def _role_perms(session: TenantSession, role_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    rows = (
        await session.execute(
            select(RolePermission.role_id, Permission.key)
            .join(Permission, Permission.id == RolePermission.permission_id)
            .where(RolePermission.role_id.in_(role_ids))
        )
    ).all()
    out: dict[uuid.UUID, list[str]] = {r: [] for r in role_ids}
    for rid, key in rows:
        out[rid].append(key)
    return {k: sorted(v) for k, v in out.items()}


@router.get("/admin/roles", response_model=list[OrgRoleOut])
async def list_roles(user: UserManager, session: TenantSession) -> list[OrgRoleOut]:
    rows = (
        await session.execute(
            select(Role, func.count(func.distinct(UserRole.user_id)))
            .outerjoin(UserRole, and_(UserRole.role_id == Role.id, UserRole.organization_id == user.org_id))
            .where(
                or_(
                    and_(Role.organization_id.is_(None), Role.key.in_(ASSIGNABLE_ROLES)),
                    Role.organization_id == user.org_id,
                )
            )
            .group_by(Role.id)
            .order_by(Role.is_system.desc(), Role.name)
        )
    ).all()
    perms = await _role_perms(session, [r.id for r, _ in rows])
    return [
        OrgRoleOut(
            id=r.id,
            key=r.key,
            name=r.name,
            is_system=r.organization_id is None,
            permissions=perms[r.id],
            members=n,
        )
        for r, n in rows
    ]


def _check_grant(user: CurrentUser, permissions: list[str]) -> list[str]:
    unknown = sorted(set(permissions) - set(PERMISSIONS))
    if unknown:
        raise AppError(f"Unknown permissions: {', '.join(unknown)}")
    beyond = sorted(set(permissions) - set(user.permissions))
    if beyond:
        raise Forbidden(f"You can only grant permissions you hold yourself (not: {', '.join(beyond)}).")
    return sorted(set(permissions))


async def _set_role_permissions(session: TenantSession, role: Role, permissions: list[str]) -> None:
    ids = dict(
        (
            await session.execute(
                select(Permission.key, Permission.id).where(Permission.key.in_(permissions))
            )
        ).all()
    )
    await session.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
    for key in permissions:
        session.add(RolePermission(role_id=role.id, permission_id=ids[key]))


@router.post(
    "/admin/roles",
    response_model=OrgRoleOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_feature("custom_roles"))],
)
async def create_role(
    data: CustomRoleIn, request: Request, user: UserManager, session: TenantSession
) -> OrgRoleOut:
    perms = _check_grant(user, data.permissions)
    slug = re.sub(r"[^a-z0-9]+", "_", data.name.lower()).strip("_")[:40] or "role"
    role = Role(
        organization_id=user.org_id,
        key=f"custom_{slug}_{secrets.token_hex(3)}",
        name=data.name,
        is_system=False,
    )
    session.add(role)
    await session.flush()
    await _set_role_permissions(session, role, perms)
    await audit(
        session,
        action="role.create",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="role",
        resource_id=role.id,
        metadata={"permissions": perms},
    )
    return OrgRoleOut(id=role.id, key=role.key, name=role.name, is_system=False, permissions=perms, members=0)


async def _custom_role(session: TenantSession, org_id: uuid.UUID, role_id: uuid.UUID) -> Role:
    role = (
        await session.execute(select(Role).where(Role.id == role_id, Role.organization_id == org_id))
    ).scalar_one_or_none()
    if role is None:
        raise NotFound("Custom role not found (system roles cannot be changed)")
    return role


@router.patch("/admin/roles/{role_id}", response_model=OrgRoleOut)
async def update_role(
    role_id: uuid.UUID, data: CustomRoleIn, request: Request, user: UserManager, session: TenantSession
) -> OrgRoleOut:
    role = await _custom_role(session, user.org_id, role_id)
    perms = _check_grant(user, data.permissions)
    role.name = data.name
    await _set_role_permissions(session, role, perms)
    members = (
        (await session.execute(select(UserRole.user_id).where(UserRole.role_id == role.id))).scalars().all()
    )
    for uid in set(members):  # permission changes take effect at once: sign the members out
        await revoke_all_sessions(session, uid, "role_changed")
    await audit(
        session,
        action="role.update",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="role",
        resource_id=role.id,
        metadata={"permissions": perms},
    )
    return OrgRoleOut(
        id=role.id,
        key=role.key,
        name=role.name,
        is_system=False,
        permissions=perms,
        members=len(set(members)),
    )


@router.delete("/admin/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_role(
    role_id: uuid.UUID, request: Request, user: UserManager, session: TenantSession
) -> Response:
    role = await _custom_role(session, user.org_id, role_id)
    if (await session.execute(select(UserRole.id).where(UserRole.role_id == role.id))).first():
        raise Conflict("The role is still assigned. Remove it from its members first.")
    await session.delete(role)
    await audit(
        session,
        action="role.delete",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="role",
        resource_id=role_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- sessions ----------------------------------------------------------------------------------------------


class AuthSessionOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime
    user_agent: str | None
    ip: str | None
    current: bool


async def _org_user(session: TenantSession, org_id: uuid.UUID, user_id: uuid.UUID) -> User:
    u = await session.get(User, user_id)
    if u is None or u.organization_id != org_id or u.deleted_at is not None:
        raise NotFound("User not found")
    return u


@router.get("/admin/users/{user_id}/sessions", response_model=list[AuthSessionOut])
async def list_sessions(
    user_id: uuid.UUID, user: UserManager, session: TenantSession
) -> list[AuthSessionOut]:
    await _org_user(session, user.org_id, user_id)
    rows = (
        await session.execute(
            select(AuthSession)
            .where(
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > utcnow(),
            )
            .order_by(AuthSession.created_at.desc())
        )
    ).scalars()
    return [
        AuthSessionOut(
            id=s.id,
            created_at=s.created_at,
            last_used_at=s.last_used_at,
            expires_at=s.expires_at,
            user_agent=s.user_agent,
            ip=str(s.ip) if s.ip else None,
            current=s.id == user.session_id,
        )
        for s in rows
    ]


@router.post("/admin/users/{user_id}/sessions/revoke", status_code=status.HTTP_204_NO_CONTENT)
async def force_logout(
    user_id: uuid.UUID, request: Request, user: UserManager, session: TenantSession
) -> Response:
    await _org_user(session, user.org_id, user_id)
    await revoke_all_sessions(session, user_id, "admin_forced")
    await audit(
        session,
        action="user.force_logout",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- audit log viewer ---------------------------------------------------------------------------------


class AuditOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    action: str
    outcome: str
    actor_type: str
    actor_user_id: uuid.UUID | None
    actor_name: str | None
    resource_type: str | None
    resource_id: uuid.UUID | None
    patient_id: uuid.UUID | None
    ip: str | None
    request_id: str | None
    metadata: dict[str, object]


@router.get("/admin/audit", response_model=list[AuditOut])
async def audit_log(
    request: Request,
    user: AuditReader,
    session: TenantSession,
    action: Annotated[str | None, Query(max_length=60, pattern=r"^[a-z_.]+$")] = None,
    actor_user_id: uuid.UUID | None = None,
    patient_id: uuid.UUID | None = None,
    resource_type: Annotated[str | None, Query(max_length=40)] = None,
    outcome: Annotated[str | None, Query(pattern=r"^(success|denied|error)$")] = None,
    since: datetime | None = None,
    until: datetime | None = None,
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[AuditOut]:
    stmt = (
        select(AuditLog, User.full_name)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(AuditLog.organization_id == user.org_id)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    )
    if action:
        stmt = stmt.where(AuditLog.action.startswith(action))
    if actor_user_id:
        stmt = stmt.where(AuditLog.actor_user_id == actor_user_id)
    if patient_id:
        stmt = stmt.where(AuditLog.patient_id == patient_id)
    if resource_type:
        stmt = stmt.where(AuditLog.resource_type == resource_type)
    if outcome:
        stmt = stmt.where(AuditLog.outcome == outcome)
    if since:
        stmt = stmt.where(AuditLog.created_at >= since)
    if until:
        stmt = stmt.where(AuditLog.created_at < until)
    if before:
        stmt = stmt.where(AuditLog.created_at < before)
    rows = (await session.execute(stmt)).all()
    await audit(
        session,
        action="audit.read",
        request=request,
        organization_id=user.org_id,
        actor_user_id=user.id,
        metadata={
            "filters": sorted(
                k
                for k, v in {
                    "action": action,
                    "actor": actor_user_id,
                    "patient": patient_id,
                    "resource_type": resource_type,
                    "outcome": outcome,
                }.items()
                if v
            )
        },
    )
    return [
        AuditOut(
            id=a.id,
            created_at=a.created_at,
            action=a.action,
            outcome=a.outcome,
            actor_type=a.actor_type,
            actor_user_id=a.actor_user_id,
            actor_name=name,
            resource_type=a.resource_type,
            resource_id=a.resource_id,
            patient_id=a.patient_id,
            ip=str(a.ip) if a.ip else None,
            request_id=a.request_id,
            metadata=dict(a.metadata_ or {}),
        )
        for a, name in rows
    ]


# --- shared note phrases -----------------------------------------------------------------------------------


class PhraseIn(Strict):
    section: str = Field(min_length=2, max_length=40, pattern=r"^[a-z_]+$")
    title: str = Field(min_length=2, max_length=120)
    text: str = Field(min_length=2, max_length=4000)
    shared: bool = False


class PhraseOut(BaseModel):
    id: uuid.UUID
    section: str
    title: str
    text: str
    shared: bool
    mine: bool


def _phrase_out(p: NotePhraseTemplate, user_id: uuid.UUID) -> PhraseOut:
    return PhraseOut(
        id=p.id,
        section=p.section,
        title=p.title,
        text=p.text,
        shared=p.owner_user_id is None,
        mine=p.created_by == user_id,
    )


@router.get("/templates/phrases", response_model=list[PhraseOut])
async def list_phrases(user: Reader, session: TenantSession, section: str | None = None) -> list[PhraseOut]:
    stmt = (
        select(NotePhraseTemplate)
        .where(
            NotePhraseTemplate.organization_id == user.org_id,
            NotePhraseTemplate.deleted_at.is_(None),
            or_(NotePhraseTemplate.owner_user_id.is_(None), NotePhraseTemplate.owner_user_id == user.id),
        )
        .order_by(NotePhraseTemplate.section, NotePhraseTemplate.title)
    )
    if section:
        stmt = stmt.where(NotePhraseTemplate.section == section)
    return [_phrase_out(p, user.id) for p in (await session.execute(stmt)).scalars()]


def _check_section(section: str) -> None:
    from app.modules.scribe.schemas import SECTION_KEYS

    if section not in SECTION_KEYS:
        raise AppError("Unknown note section.")


@router.post("/templates/phrases", response_model=PhraseOut, status_code=status.HTTP_201_CREATED)
async def create_phrase(
    data: PhraseIn, user: Annotated[CurrentUser, Depends(require("note:edit"))], session: TenantSession
) -> PhraseOut:
    _check_section(data.section)
    if data.shared and not user.has("org:manage"):
        raise Forbidden("Only an administrator can share a phrase with the whole organization.")
    p = NotePhraseTemplate(
        organization_id=user.org_id,
        owner_user_id=None if data.shared else user.id,
        section=data.section,
        title=data.title,
        text=data.text,
        created_by=user.id,
    )
    session.add(p)
    await session.flush()
    return _phrase_out(p, user.id)


@router.delete("/templates/phrases/{phrase_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_phrase(
    phrase_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require("note:edit"))], session: TenantSession
) -> Response:
    p = (
        await session.execute(
            select(NotePhraseTemplate).where(
                NotePhraseTemplate.organization_id == user.org_id,
                NotePhraseTemplate.id == phrase_id,
                NotePhraseTemplate.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if p is None:
        raise NotFound()
    if p.owner_user_id is None and not user.has("org:manage"):
        raise Forbidden("Only an administrator can remove a shared phrase.")
    if p.owner_user_id is not None and p.owner_user_id != user.id:
        raise NotFound()
    p.deleted_at = utcnow()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
