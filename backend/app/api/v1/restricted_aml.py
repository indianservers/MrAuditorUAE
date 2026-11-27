"""Restricted onboarding API. No AML case or document enters generic audit search."""

import uuid
import zipfile
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import or_, select
from starlette.concurrency import run_in_threadpool

from app.core.dependencies import DB, Context, require
from app.modules.audit_execution.evidence import scan, validate_file
from app.modules.enterprise_ai.business import case_scope
from app.modules.jurisdictions.ae import restricted_aml as s
from app.modules.lineage.storage import ObjectStore, hash_file


async def no_store(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/ai/engagements/{eid}/restricted-aml",
    tags=["Restricted UAE AML onboarding"],
    dependencies=[Depends(no_store)],
)
Actor = Annotated[Context, Depends(require("ai.investigation.read"))]


@router.get("")
async def listing(eid: uuid.UUID, db: DB, ctx: Actor):
    await case_scope(db, ctx, eid, 48)
    rows = (
        await db.scalars(
            select(s.AMLCase)
            .where(
                s.AMLCase.tenant_id == ctx.tenant_id,
                s.AMLCase.engagement_id == eid,
                or_(s.AMLCase.created_by == ctx.user_id, s.AMLCase.reviewer_id == ctx.user_id),
            )
            .order_by(s.AMLCase.updated_at.desc())
            .limit(100)
        )
    ).all()
    items = []
    for row in rows:
        try:
            items.append(await s.view(db, ctx, row))
        except HTTPException as exc:
            if exc.status_code in {403, 404}:
                continue
            raise
    return dict(items=items, scope="PREPARER_AND_DESIGNATED_REVIEWER_ONLY")


@router.post("", status_code=201)
async def create(eid: uuid.UUID, data: s.AMLInput, db: DB, ctx: Actor, request: Request):
    return await s.create(db, ctx, eid, data, request.state.request_id)


@router.get("/{cid}")
async def detail(eid: uuid.UUID, cid: uuid.UUID, db: DB, ctx: Actor):
    return await s.view(db, ctx, await s.authorized(db, ctx, eid, cid))


@router.patch("/{cid}")
async def update(
    eid: uuid.UUID, cid: uuid.UUID, data: s.AMLUpdate, db: DB, ctx: Actor, request: Request
):
    return await s.update(db, ctx, eid, cid, data, request.state.request_id)


@router.post("/{cid}/actions")
async def transition(
    eid: uuid.UUID, cid: uuid.UUID, data: s.AMLAction, db: DB, ctx: Actor, request: Request
):
    return await s.transition(db, ctx, eid, cid, data, request.state.request_id)


@router.get("/{cid}/history")
async def history(eid: uuid.UUID, cid: uuid.UUID, db: DB, ctx: Actor):
    await s.authorized(db, ctx, eid, cid)
    rows = (
        await db.scalars(
            select(s.AMLRevision)
            .where(s.AMLRevision.tenant_id == ctx.tenant_id, s.AMLRevision.case_id == cid)
            .order_by(s.AMLRevision.version)
        )
    ).all()
    return dict(
        items=[
            dict(version=r.version, created_at=r.created_at.isoformat(), snapshot=r.snapshot)
            for r in rows
        ]
    )


@router.post("/{cid}/files", status_code=201)
async def upload(
    eid: uuid.UUID,
    cid: uuid.UUID,
    db: DB,
    ctx: Actor,
    request: Request,
    file: Annotated[UploadFile, File()],
    version: int = Query(ge=1),
):
    from app.core.config import settings
    from app.modules.audit_execution.access import engagement_permissions
    from app.modules.saas.storage import put_private

    await engagement_permissions(db, ctx, eid, "audit.evidence.upload")

    obj = await s.authorized(db, ctx, eid, cid, mutable=True)
    if obj.created_by != ctx.user_id or obj.status not in {"DRAFT", "REVISED"}:
        raise HTTPException(409, "Only the preparer may add evidence to an editable case")
    if obj.version != version:
        raise HTTPException(409, "Case version changed")
    if file.size is None or file.size > settings().max_upload_bytes:
        raise HTTPException(413, "Evidence exceeds upload limit")
    try:
        media = await run_in_threadpool(validate_file, file.file, file.filename or "")
        status = await run_in_threadpool(scan, file.file)
        if status == "REJECTED":
            raise HTTPException(422, "Evidence rejected by scanner")
        file.file.seek(0)
        metadata = await put_private(db, ctx, file.file)
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        raise HTTPException(422, str(exc)) from None
    existing = await s.files(db, obj)
    row = s.AMLFile(
        tenant_id=ctx.tenant_id,
        created_by=ctx.user_id,
        case_id=obj.id,
        number=max((r.number for r in existing), default=0) + 1,
        filename=Path(file.filename or "evidence").name[:200],
        media_type=media,
        scan_status=status,
        **metadata,
    )
    db.add(row)
    obj.version += 1
    await s.revision(
        db,
        ctx,
        obj,
        "evidence_uploaded",
        "Private evidence stored with scan status",
        request.state.request_id,
    )
    return await s.view(db, ctx, obj)


@router.get("/{cid}/files/{fid}/download")
async def download(eid: uuid.UUID, cid: uuid.UUID, fid: uuid.UUID, db: DB, ctx: Actor):
    await s.authorized(db, ctx, eid, cid)
    row = await db.scalar(
        select(s.AMLFile).where(
            s.AMLFile.tenant_id == ctx.tenant_id, s.AMLFile.case_id == cid, s.AMLFile.id == fid
        )
    )
    if not row:
        raise HTTPException(404, "Private evidence unavailable")
    if row.scan_status != "CLEAN":
        raise HTTPException(409, "Clean private evidence is required for download")

    def read():
        with ObjectStore().local(row.object_key, row.object_version) as path:
            if hash_file(path) != row.sha256:
                raise HTTPException(409, "Private evidence integrity differs")
            return path.read_bytes()

    data = await run_in_threadpool(read)
    return Response(
        content=data,
        media_type=row.media_type,
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(row.filename),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
