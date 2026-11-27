"""Unified authorized UAE obligations and evidence requests, using existing GRC/CT records."""

from datetime import date

from fastapi import HTTPException
from sqlalchemy import select

from app.modules.audit_execution.models import AuditRecord
from app.modules.enterprise_ai.security import digest


async def population(db, ctx, eid):
    from app.modules.audit_execution.service import get_record

    rows = (
        await db.scalars(
            select(AuditRecord)
            .where(
                AuditRecord.tenant_id == ctx.tenant_id,
                AuditRecord.engagement_id == eid,
                AuditRecord.kind.in_(["grc-obligation", "tax-deadline", "requests"]),
                AuditRecord.status != "ARCHIVED",
            )
            .order_by(AuditRecord.id)
            .limit(1001)
        )
    ).all()
    if len(rows) > 1000:
        raise HTTPException(
            422, "Calendar population exceeds 1000 records; narrow the engagement scope"
        )
    allowed = []
    for row in rows:
        try:
            await get_record(db, ctx, eid, row.id, lock=False)
        except HTTPException as exc:
            if exc.status_code in {403, 404}:
                continue
            raise
        allowed.append(row)
    return allowed


async def fingerprint(db, ctx, eid):
    return digest([[str(r.id), r.version, r.status] for r in await population(db, ctx, eid)])


async def assess(db, ctx, eid, as_of: date):
    from app.modules.lineage.working_papers import freshness

    rows = await population(db, ctx, eid)
    entries = []
    deps = []
    for row in rows:
        body = row.body
        due = (
            body.get("extension_deadline")
            or body.get("deadline")
            or body.get("assessed_due_date")
            or body.get("due_date")
        )
        approved = row.status in {"APPROVED", "LOCKED"}
        current = await freshness(db, ctx, row) == "CURRENT"
        jurisdiction = body.get("jurisdiction_scope") or {}
        applicability = jurisdiction.get("applicability", "REVIEW_REQUIRED")
        if row.kind == "grc-obligation" and jurisdiction.get("obligation_country") not in {
            None,
            "AE",
        }:
            continue
        complete = body.get("filing_stage") in {"submitted", "acknowledged"} or row.status in {
            "CLOSED",
            "COMPLETED",
        }
        days = (date.fromisoformat(due) - as_of).days if due else None
        entries.append(
            dict(
                record_id=str(row.id),
                reference=row.reference,
                title=row.title,
                kind=row.kind,
                version=row.version,
                owner_id=body.get("owner_id"),
                due_date=due,
                days_until_due=days,
                status="COMPLETED"
                if complete
                else "REVIEW_REQUIRED"
                if not current or (row.kind != "requests" and not approved)
                else "DATE_UNRESOLVED"
                if due is None
                else "OVERDUE"
                if days is not None and days < 0
                else "UPCOMING",
                applicability=applicability,
                deadline_kind=body.get(
                    "deadline_kind",
                    "reviewed_tax_assessment" if row.kind == "tax-deadline" else "unresolved",
                ),
                notification_preference=body.get("notifications_enabled", False),
                reminder_days=body.get("reminder_days", []),
                freshness="CURRENT" if current else "STALE",
            )
        )
        deps.append(dict(type="record", id=str(row.id), version=row.version))
    entries.sort(key=lambda e: (e["due_date"] is None, e["due_date"] or "", e["reference"]))
    return dict(
        engine="uae-unified-compliance-calendar/1",
        as_of=as_of.isoformat(),
        items=entries,
        population_sha256=await fingerprint(db, ctx, eid),
        scope="AUTHORIZED_CURRENT_ENGAGEMENT",
        automatic_legal_applicability=False,
        filing_acceptance_verified=False,
        notification_channel="Existing GRC in-app reminders use approved obligations and recorded preferences",
        external_messages_sent=0,
    ), deps
