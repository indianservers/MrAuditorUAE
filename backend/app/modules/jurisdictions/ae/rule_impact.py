"""Authorized, bounded rule-reference impact graph; no rule is applied automatically."""

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select

from app.modules.audit_execution.models import AuditRecord
from app.modules.enterprise_ai.security import digest
from app.modules.intelligence.models import IntelligenceEvent


def rule_fingerprint(row):
    if row.kind in {"tax-rule", "vat-rule", "tp-rule"} and all(
        row.body.get(k) is not None for k in ("rule_key", "rule_version", "source_document_version")
    ):
        return digest(
            {
                "kind": row.kind,
                **{
                    k: row.body.get(k)
                    for k in (
                        "rule_key",
                        "rule_version",
                        "source_document_version",
                        "effective_from",
                        "effective_to",
                    )
                },
            }
        )
    # Exact reviewed content is the only fallback; no fuzzy legal equivalence.
    return digest(
        {
            "kind": row.kind,
            "body": {
                k: v
                for k, v in row.body.items()
                if k not in {"review_cycle", "review_stage", "review_approvers"}
            },
        }
    )


def identifiers(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from identifiers(item)
    elif isinstance(value, list):
        for item in value:
            yield from identifiers(item)
    elif isinstance(value, str):
        try:
            yield str(uuid.UUID(value))
        except ValueError:
            pass


async def population(db, ctx, eid):
    from app.modules.audit_execution.service import get_record
    from app.modules.ifrs import service as ifrs
    from app.modules.ifrs.models import CalculationRun
    from app.modules.intelligence.service import event
    from app.modules.tax import service as tax
    from app.modules.tax.models import TaxRun
    from app.modules.tp import service as tp
    from app.modules.tp.models import TPRun
    from app.modules.vat import service as vat
    from app.modules.vat.models import VATRun

    nodes = []

    async def permitted(call):
        try:
            return await call
        except HTTPException as exc:
            if exc.status_code in {403, 404, 409}:
                return None
            raise

    records = (
        await db.scalars(
            select(AuditRecord)
            .where(AuditRecord.tenant_id == ctx.tenant_id, AuditRecord.engagement_id == eid)
            .order_by(AuditRecord.id)
            .limit(1001)
        )
    ).all()
    if len(records) > 1000:
        raise HTTPException(422, "Impact scan exceeds 1000 records; qualified queued scan required")
    for row in records:
        if not await permitted(get_record(db, ctx, eid, row.id, lock=False)):
            continue
        nodes.append(
            dict(
                id=str(row.id),
                type="record",
                version=row.version,
                label=row.reference,
                refs=set(identifiers(row.body)),
                rule_fingerprint=rule_fingerprint(row)
                if row.status in {"APPROVED", "LOCKED"}
                else None,
            )
        )
    events = (
        await db.scalars(
            select(IntelligenceEvent)
            .where(
                IntelligenceEvent.tenant_id == ctx.tenant_id, IntelligenceEvent.engagement_id == eid
            )
            .order_by(IntelligenceEvent.id)
            .limit(1001)
        )
    ).all()
    if len(events) > 1000:
        raise HTTPException(422, "Impact scan exceeds 1000 retained events")
    for row in events:
        if row.kind == "business-action" and row.body.get("action") in {
            "rule-impact",
            "firm-rule-impact",
        }:
            continue
        if not await permitted(event(db, ctx, eid, row.id)):
            continue
        nodes.append(
            dict(
                id=str(row.id),
                type="event",
                version=row.version,
                label=row.kind,
                refs=set(identifiers(row.dependencies)),
            )
        )
    engines: list[tuple[Any, str, Any]] = [
        (CalculationRun, "ifrs", ifrs.run),
        (TaxRun, "tax", tax.run),
        (VATRun, "vat", vat.run),
        (TPRun, "tp", tp.get_run),
    ]
    for model, family, getter in engines:
        runs = (
            await db.scalars(
                select(model)
                .where(model.tenant_id == ctx.tenant_id, model.engagement_id == eid)
                .order_by(model.id)
                .limit(501)
            )
        ).all()
        if len(runs) > 500:
            raise HTTPException(422, "Impact scan exceeds 500 runs per specialist")
        for row in runs:
            if not await permitted(getter(db, ctx, eid, row.id)):
                continue
            refs = set(identifiers(row.dependencies))
            refs.add(str(row.record_id))
            nodes.append(
                dict(id=str(row.id), type=family, version=row.sha256, label=row.kind, refs=refs)
            )
    return nodes


async def fingerprint(db, ctx, eid):
    nodes = await population(db, ctx, eid)
    return digest([{**n, "refs": sorted(n["refs"])} for n in nodes])


async def assess(db, ctx, eid, schedule):
    nodes = await population(db, ctx, eid)
    roots = {r["old_source_id"] for r in schedule.rows}
    affected = set(roots)
    for _ in range(100):
        added = {n["id"] for n in nodes if n["refs"] & affected} - affected
        if not added:
            break
        affected |= added
    else:
        raise HTTPException(422, "Rule impact graph exceeds 100 propagation levels")
    return dict(
        engine="verified-rule-reference-impact/1",
        scope="CURRENT_AUTHORIZED_ENGAGEMENT_ONLY",
        affected_items=[
            {k: v for k, v in n.items() if k != "refs"}
            for n in nodes
            if n["id"] in affected and n["id"] not in roots
        ],
        population_sha256=digest([{**n, "refs": sorted(n["refs"])} for n in nodes]),
        access_filtered=True,
        rule_applied=False,
        implementation_tasks="Prepare independently reviewed tasks through the controlled review-task action",
        professional_conclusion=None,
    )


async def firm_population(db, ctx, engagement_ids):
    from app.modules.enterprise_ai.business import case_scope

    scopes = []
    for eid in engagement_ids:
        eng, _, _ = await case_scope(db, ctx, uuid.UUID(str(eid)), 151)
        nodes = await population(db, ctx, eng.id)
        scopes.append(
            dict(
                engagement_id=str(eng.id),
                entity_id=str(eng.entity_id),
                period_id=str(eng.period_id) if eng.period_id else None,
                nodes=[{**n, "refs": sorted(n["refs"])} for n in nodes],
            )
        )
    return scopes


async def authorize_snapshot(db, ctx, output):
    """Every retained cross-client item is reauthorized before any serialization."""
    from app.modules.audit_execution.service import get_record
    from app.modules.enterprise_ai.business import case_scope
    from app.modules.ifrs import service as ifrs
    from app.modules.intelligence.service import event
    from app.modules.tax import service as tax
    from app.modules.tp import service as tp
    from app.modules.vat import service as vat

    getters = {
        "record": get_record,
        "event": event,
        "ifrs": ifrs.run,
        "tax": tax.run,
        "tp": tp.get_run,
        "vat": vat.run,
    }
    for entry in output["engagements"]:
        eid = uuid.UUID(entry["engagement_id"])
        await case_scope(db, ctx, eid, 151)
        for item in entry["affected_items"]:
            await getters[item["type"]](db, ctx, eid, uuid.UUID(item["id"]))


async def assess_firm(db, ctx, home_eid, schedule, engagement_ids):
    from app.db.models.platform import FinancialPeriod
    from app.modules.enterprise_ai.security import source

    signatures = set()
    for row in schedule.rows:
        old = await source(db, ctx, home_eid, uuid.UUID(row["old_source_id"]))
        signatures.add(rule_fingerprint(old))
    scopes = await firm_population(db, ctx, engagement_ids)
    entries = []
    for scope in scopes:
        nodes = scope["nodes"]
        roots = {n["id"] for n in nodes if n.get("rule_fingerprint") in signatures}
        affected = set(roots)
        for _ in range(100):
            added = {n["id"] for n in nodes if set(n["refs"]) & affected} - affected
            if not added:
                break
            affected |= added
        else:
            raise HTTPException(422, "Firm rule impact exceeds 100 dependency levels")
        period = (
            await db.get(FinancialPeriod, uuid.UUID(scope["period_id"]))
            if scope["period_id"]
            else None
        )
        intersects = bool(
            period
            and any(
                period.start_date.isoformat() <= r["affected_period_end"]
                and period.end_date.isoformat()
                >= max(r["affected_period_start"], r["effective_from"])
                for r in schedule.rows
            )
        )
        entries.append(
            {k: v for k, v in scope.items() if k != "nodes"}
            | dict(
                period_intersects_amendment=intersects,
                affected_items=[
                    {k: v for k, v in n.items() if k not in {"refs", "rule_fingerprint"}}
                    for n in nodes
                    if n["id"] in affected
                ],
                matched_rule_records=sorted(roots),
            )
        )
    return dict(
        engine="verified-firm-rule-impact/1",
        scope="EXPLICIT_AUTHORIZED_UAE_ENGAGEMENTS",
        engagement_ids=list(engagement_ids),
        engagements=entries,
        population_sha256=digest(scopes),
        rule_applied=False,
        matching="Exact native rule key/version/source-document/effective-dates or exact reviewed content",
        professional_conclusion=None,
    )
