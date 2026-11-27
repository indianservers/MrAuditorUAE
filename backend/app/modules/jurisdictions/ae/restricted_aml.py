"""Private AML onboarding cases, separate from broadly searchable audit records/events."""

import uuid
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, StrictBool
from sqlalchemy import ForeignKeyConstraint, UniqueConstraint, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.platform import Owned
from app.modules.audit_execution.schemas import Strict


class AMLCase(Owned, Base):
    __tablename__ = "uae_aml_cases"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "created_by", "idempotency_key"),
        ForeignKeyConstraint(
            ["tenant_id", "engagement_id"], ["engagements.tenant_id", "engagements.id"]
        ),
    )
    engagement_id: Mapped[uuid.UUID]
    reviewer_id: Mapped[uuid.UUID]
    policy_version: Mapped[int]
    reference: Mapped[str]
    title: Mapped[str]
    facts: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(default="DRAFT")
    version: Mapped[int] = mapped_column(default=1)
    idempotency_key: Mapped[str]
    request_sha256: Mapped[str]
    __mapper_args__ = {"version_id_col": version}


class AMLFile(Owned, Base):
    __tablename__ = "uae_aml_files"
    __table_args__ = (
        UniqueConstraint("case_id", "number"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["uae_aml_cases.tenant_id", "uae_aml_cases.id"]
        ),
    )
    case_id: Mapped[uuid.UUID]
    number: Mapped[int]
    filename: Mapped[str]
    media_type: Mapped[str]
    scan_status: Mapped[str]
    object_key: Mapped[str]
    object_version: Mapped[str]
    sha256: Mapped[str]
    size: Mapped[int]


class AMLRevision(Owned, Base):
    __tablename__ = "uae_aml_revisions"
    __table_args__ = (
        UniqueConstraint("case_id", "version"),
        ForeignKeyConstraint(
            ["tenant_id", "case_id"], ["uae_aml_cases.tenant_id", "uae_aml_cases.id"]
        ),
    )
    case_id: Mapped[uuid.UUID]
    version: Mapped[int]
    snapshot: Mapped[dict] = mapped_column(JSONB)


class AMLFacts(Strict):
    framework: Literal["AE_MAINLAND", "DIFC", "ADGM", "FREE_ZONE_SPECIFIC"]
    jurisdiction_name: str = Field(min_length=3, max_length=200)
    policy_source_id: uuid.UUID
    applicability: Literal["assessed_applicable", "assessed_not_applicable", "unresolved"]
    identification_reviewed: StrictBool
    ownership_reviewed: StrictBool
    screening_reviewed: StrictBool
    risk_assessment: str = Field(min_length=10, max_length=6000)
    proposed_decision: Literal["accept", "decline", "escalate", "unresolved"]
    rationale: str = Field(min_length=10, max_length=6000)


class AMLInput(Strict):
    reference: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=300)
    reviewer_id: uuid.UUID
    facts: AMLFacts
    idempotency_key: str = Field(min_length=8, max_length=100)


class AMLUpdate(Strict):
    version: int = Field(strict=True, ge=1)
    facts: AMLFacts


class AMLAction(Strict):
    version: int = Field(strict=True, ge=1)
    action: Literal["submit", "approve", "return", "reopen", "reject"]
    comments: str = Field(min_length=10, max_length=4000)


async def authorized(db, ctx, eid, cid, *, mutable=False):
    from app.modules.audit_execution.service import engagement
    from app.modules.enterprise_ai.business import case_scope

    await case_scope(db, ctx, eid, 48, "ai.workflow.run" if mutable else "ai.investigation.read")
    await engagement(db, ctx, eid, "audit.evidence.review", mutable, lock=mutable)
    query = select(AMLCase).where(
        AMLCase.tenant_id == ctx.tenant_id, AMLCase.engagement_id == eid, AMLCase.id == cid
    )
    obj = await db.scalar(query.with_for_update() if mutable else query)
    if not obj or ctx.user_id not in {obj.created_by, obj.reviewer_id}:
        raise HTTPException(404, "Restricted case unavailable")
    from app.modules.audit_execution.service import get_record

    await get_record(db, ctx, eid, uuid.UUID(obj.facts["policy_source_id"]), lock=False)
    return obj


async def check_facts(db, ctx, eid, facts):
    from app.modules.enterprise_ai.security import source

    return (await source(db, ctx, eid, uuid.UUID(str(facts["policy_source_id"])))).version


async def files(db, obj):
    return (
        await db.scalars(
            select(AMLFile)
            .where(AMLFile.tenant_id == obj.tenant_id, AMLFile.case_id == obj.id)
            .order_by(AMLFile.number)
        )
    ).all()


def file_view(row):
    return dict(
        id=str(row.id),
        number=row.number,
        filename=row.filename,
        media_type=row.media_type,
        scan_status=row.scan_status,
        sha256=row.sha256,
        size=row.size,
    )


async def view(db, ctx, obj):
    from app.modules.enterprise_ai.business import case_scope

    await case_scope(db, ctx, obj.engagement_id, 48)
    if ctx.user_id not in {obj.created_by, obj.reviewer_id}:
        raise HTTPException(404, "Restricted case unavailable")
    from app.modules.audit_execution.service import get_record
    from app.modules.lineage.working_papers import freshness

    policy = await get_record(
        db, ctx, obj.engagement_id, uuid.UUID(obj.facts["policy_source_id"]), lock=False
    )
    current = (
        policy.version == obj.policy_version
        and policy.status in {"APPROVED", "LOCKED"}
        and await freshness(db, ctx, policy) == "CURRENT"
    )
    return dict(
        freshness="CURRENT" if current else "STALE",
        can_prepare=ctx.user_id == obj.created_by,
        can_decide=ctx.user_id == obj.reviewer_id,
        contract="restricted-uae-aml/1",
        policy_version=obj.policy_version,
        id=str(obj.id),
        engagement_id=str(obj.engagement_id),
        reference=obj.reference,
        title=obj.title,
        created_by=str(obj.created_by),
        reviewer_id=str(obj.reviewer_id),
        facts=obj.facts,
        status=obj.status,
        version=obj.version,
        files=[file_view(f) for f in await files(db, obj)],
        execution_mode="rules_baseline",
        language_mode="unavailable",
        external_screening_performed=False,
        client_acceptance_executed=False,
    )


async def revision(db, ctx, obj, action, comments, request_id):
    from app.modules.audit_log.service import record

    await db.flush()
    db.add(
        AMLRevision(
            tenant_id=ctx.tenant_id,
            created_by=ctx.user_id,
            case_id=obj.id,
            version=obj.version,
            snapshot=dict(
                reference=obj.reference,
                title=obj.title,
                reviewer_id=str(obj.reviewer_id),
                facts=obj.facts,
                policy_version=obj.policy_version,
                status=obj.status,
                action=action,
                comments=comments,
                files=[file_view(f) for f in await files(db, obj)],
            ),
        )
    )
    record(
        db,
        ctx,
        "restricted_aml." + action,
        obj.id,
        request_id,
        dict(engagement_id=str(obj.engagement_id), version=obj.version),
    )
    await db.flush()


async def create(db, ctx, eid, data, request_id):
    from app.core.dependencies import Context
    from app.modules.audit_execution.access import engagement_permissions
    from app.modules.audit_execution.service import engagement
    from app.modules.enterprise_ai.business import case_scope
    from app.modules.enterprise_ai.security import digest
    from app.modules.enterprise_ai.service import locked

    await case_scope(db, ctx, eid, 48, "ai.workflow.run")
    await engagement(db, ctx, eid, "workingpaper.create", True)
    if data.reviewer_id == ctx.user_id:
        raise HTTPException(422, "Designate an independent reviewer")
    await engagement_permissions(
        db, Context(data.reviewer_id, ctx.tenant_id, frozenset()), eid, "audit.evidence.review"
    )
    await locked(db, ctx, "aml:" + str(ctx.user_id) + ":" + data.idempotency_key)
    sha = digest(data.model_dump(mode="json"))
    previous = await db.scalar(
        select(AMLCase).where(
            AMLCase.tenant_id == ctx.tenant_id,
            AMLCase.created_by == ctx.user_id,
            AMLCase.idempotency_key == data.idempotency_key,
        )
    )
    if previous:
        if previous.request_sha256 != sha or previous.engagement_id != eid:
            raise HTTPException(409, "Idempotency key payload differs")
        return await view(db, ctx, previous)
    facts = data.facts.model_dump(mode="json")
    policy_version = await check_facts(db, ctx, eid, facts)
    obj = AMLCase(
        tenant_id=ctx.tenant_id,
        created_by=ctx.user_id,
        engagement_id=eid,
        reviewer_id=data.reviewer_id,
        reference=data.reference,
        title=data.title,
        facts=facts,
        policy_version=policy_version,
        idempotency_key=data.idempotency_key,
        request_sha256=sha,
    )
    db.add(obj)
    await revision(db, ctx, obj, "created", "Restricted onboarding draft", request_id)
    return await view(db, ctx, obj)


async def update(db, ctx, eid, cid, data, request_id):
    obj = await authorized(db, ctx, eid, cid, mutable=True)
    if obj.version != data.version:
        raise HTTPException(409, "Case version changed")
    if ctx.user_id != obj.created_by or obj.status not in {"DRAFT", "REVISED"}:
        raise HTTPException(409, "Only the preparer may edit a returned or draft case")
    facts = data.facts.model_dump(mode="json")
    policy_version = await check_facts(db, ctx, eid, facts)
    obj.facts = facts
    obj.policy_version = policy_version
    obj.version += 1
    await revision(db, ctx, obj, "updated", "Reviewed facts revised", request_id)
    return await view(db, ctx, obj)


async def transition(db, ctx, eid, cid, data, request_id):
    obj = await authorized(db, ctx, eid, cid, mutable=True)
    if obj.version != data.version:
        raise HTTPException(409, "Case version changed")
    if data.action == "submit":
        if ctx.user_id != obj.created_by or obj.status not in {"DRAFT", "REVISED"}:
            raise HTTPException(409, "Editable preparer case required")
        target = "UNDER_REVIEW"
    elif data.action in {"approve", "reject", "return"}:
        if ctx.user_id != obj.reviewer_id:
            raise HTTPException(403, "Only the designated independent reviewer may decide")
        if obj.status != "UNDER_REVIEW":
            raise HTTPException(409, "Submitted case required")
        target = {"approve": "APPROVED", "reject": "REJECTED", "return": "REVISED"}[data.action]
    else:
        if ctx.user_id != obj.reviewer_id or obj.status not in {"APPROVED", "REJECTED"}:
            raise HTTPException(409, "Designated reviewer must reopen a decided case")
        target = "REVISED"
    if data.action in {"submit", "approve"}:
        if await check_facts(db, ctx, eid, obj.facts) != obj.policy_version:
            raise HTTPException(409, "Adopted policy version changed; return for reassessment")
        latest = {f.filename: f for f in await files(db, obj)}
        if not latest or any(f.scan_status != "CLEAN" for f in latest.values()):
            raise HTTPException(
                409, "Current clean private evidence is required for every document"
            )
        if (
            obj.facts["applicability"] == "unresolved"
            or obj.facts["proposed_decision"] == "unresolved"
            or not all(
                obj.facts[k]
                for k in ["identification_reviewed", "ownership_reviewed", "screening_reviewed"]
            )
        ):
            raise HTTPException(409, "Resolve applicability and required due-diligence reviews")
    obj.status = target
    obj.version += 1
    await revision(db, ctx, obj, data.action, data.comments, request_id)
    return await view(db, ctx, obj)
