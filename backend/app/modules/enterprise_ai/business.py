"""Business-question adapters call the same governed services as specialist UIs."""

import uuid
from typing import Literal

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select

from app.modules.audit_execution import service as audit
from app.modules.audit_execution.models import AuditRecord
from app.modules.audit_execution.schemas import RecordInput, Strict
from app.modules.enterprise_ai.security import digest, scope, serial
from app.modules.jurisdictions.ae.use_cases import CASES, MANIFEST, implementation_sha256
from app.modules.jurisdictions.workspace import resolved


class Execute(Strict):
    action: Literal[
        "advanced-review",
        "refresh-source-bindings",
        "rule-impact",
        "firm-rule-impact",
        "inspect-provenance",
        "workbook-integrity",
        "file-readiness",
        "compliance-calendar",
        "calculate",
        "registration-exposure",
        "historical-vat-errors",
        "fx-review",
        "prepare-readiness-pack",
        "request-approved-export",
        "workflow",
        "draft-workpaper",
        "draft-finding",
        "draft-evidence-request",
        "draft-review-task",
        "draft-client-query",
        "propose-adjustment",
    ]
    idempotency_key: str = Field(min_length=8, max_length=100)
    record_id: uuid.UUID | None = None
    payload: dict = Field(default_factory=dict)


async def case_scope(db, ctx, eid, identifier, permission="ai.investigation.read"):
    eng = await scope(db, ctx, eid, permission)
    package, context = await resolved(db, ctx, eng)
    if package.country != "AE":
        raise HTTPException(422, "This use case belongs to the UAE jurisdiction package")
    if identifier == 48:
        from app.modules.audit_execution.access import engagement_permissions

        await engagement_permissions(db, ctx, eid, "audit.evidence.review")
    case = CASES.get(identifier)
    if case is None:
        raise HTTPException(404, "Unknown UAE business use case")
    if identifier >= 51:
        await advanced_read_permissions(db, ctx, eid, case)
    return eng, case, context


async def advanced_read_permissions(db, ctx, eid, case):
    from app.modules.audit_execution.access import engagement_permissions

    if case.id >= 101 and set(case.engines) & {"E12", "E13", "E14", "E15", "E17", "E18"}:
        await engagement_permissions(db, ctx, eid, "accounting.read")
    if "E16" in case.engines:
        await engagement_permissions(db, ctx, eid, "audit.evidence.review")
    for engine, permission in {
        "E03": "accounting.read",
        "E04": "vat.read",
        "E05": "tax.profile.read",
        "E06": "tax.profile.read",
        "E07": "tp.read",
        "E08": "dmtt.read",
        "E09": "ifrs.read",
    }.items():
        if engine in case.engines:
            await engagement_permissions(db, ctx, eid, permission)


async def inputs(db, ctx, eid, identifier, limit=20):
    eng, case, context = await case_scope(db, ctx, eid, identifier)
    package, _ = await resolved(db, ctx, eng)
    # Each row goes through its specialist getter; existence alone never grants access.
    candidates = (
        await db.scalars(
            select(AuditRecord)
            .where(
                AuditRecord.tenant_id == ctx.tenant_id,
                AuditRecord.engagement_id == eid,
                AuditRecord.kind.in_(case.input_kinds),
                AuditRecord.status != "ARCHIVED",
            )
            .order_by(
                (AuditRecord.body["advanced_input"]["use_case_id"].astext == str(identifier))
                .desc()
                .nullslast(),
                AuditRecord.updated_at.desc(),
                AuditRecord.id.desc(),
            )
            .limit(limit)
        )
    ).all()
    rows = []
    for candidate in candidates:
        try:
            obj = await audit.get_record(db, ctx, eid, candidate.id, lock=False)
        except HTTPException as exc:
            if exc.status_code in {403, 404}:
                continue
            raise
        rows.append(
            {
                "id": str(obj.id),
                "kind": obj.kind,
                "title": obj.title,
                "version": obj.version,
                "status": obj.status,
                "reference": obj.reference,
                "advanced_case_id": (obj.body.get("advanced_input") or {}).get("use_case_id"),
                "source_bindings_count": len(obj.body.get("source_bindings", [])),
            }
        )
    if identifier >= 51:
        from app.modules.intelligence.models import IntelligenceEvent
        from app.modules.intelligence.service import current

        for row in rows:
            preview = await db.scalar(
                select(IntelligenceEvent)
                .where(
                    IntelligenceEvent.tenant_id == ctx.tenant_id,
                    IntelligenceEvent.engagement_id == eid,
                    IntelligenceEvent.kind == "business-action",
                    IntelligenceEvent.body["action"].astext == "draft-auto-recalculation",
                    IntelligenceEvent.body["output"]["input_record_id"].astext == row["id"],
                )
                .order_by(IntelligenceEvent.created_at.desc())
                .limit(1)
            )
            if preview and await current(db, ctx, preview):
                row["draft_preview_id"] = str(preview.id)
    return {
        "use_case": case.model_dump(),
        "items": rows,
        "context_version": context["version"],
        "context_receipt": {
            "case_catalogue_sha256": digest(MANIFEST),
            "shared_implementation_sha256": implementation_sha256(),
            "type": "jurisdiction",
            "id": str(eid),
            "country": "AE",
            "version": context["version"],
            "sha256": package.package_sha256,
        },
        "missing_information": case.required_information,
        "checklist_meaning": "Required facts to verify in source records; collection does not establish their truth",
        "execution_mode": "deterministic_source_collection",
        "professional_conclusion": None,
        "module_url": module_url(case, eid),
    }


def module_url(case, eid):
    overrides = {
        1: f"/vat/{eid}/rules",
        20: f"/tp/{eid}/relationships",
        25: f"/engagements/{eid}/planning",
        26: f"/engagements/{eid}/materiality",
        27: "/audit/analytics",
        38: f"/engagements/{eid}/findings",
        45: f"/ifrs/{eid}/trial-balance",
    }
    if case.id in overrides:
        return overrides[case.id]
    if case.workflow:
        return f"/intelligence/{eid}/country-workflow"
    family = case.calculation.family if case.calculation else "audit"
    if family == "audit":
        return f"/engagements/{eid}/working-papers"
    if family == "dmtt":
        return "/pillar-two/scope"
    if family == "ifrs":
        kind = case.calculation.kind
        area = {
            "lease": "leases",
            "profile": "dashboard",
            "employee-benefits": "employee-benefits",
        }.get(kind, kind)
        return f"/ifrs/{eid}/{area}"
    if family == "vat" and case.calculation.kind == "einvoicing":
        return f"/vat/{eid}/einvoicing"
    return f"/{family}/{eid}/" + {
        "tax": "taxpayers",
        "vat": "invoices",
        "ifrs": "schedules",
        "tp": "loans",
        "dmtt": "scope",
        "audit": "working-papers",
    }.get(family, "working-papers")


async def execute(db, ctx, eid, identifier, data: Execute, request_id):
    eng, case, _ = await case_scope(db, ctx, eid, identifier, "ai.workflow.run")
    await audit.engagement(db, ctx, eid, "ai.workflow.run", True)
    if identifier == 48 and (
        data.action.startswith("draft-") or data.action == "propose-adjustment"
    ):
        raise HTTPException(
            409,
            "Use the restricted AML case workspace; generic drafts cannot copy private onboarding facts into broader-access records",
        )
    from app.modules.enterprise_ai.service import locked
    from app.modules.intelligence import service as intelligence
    from app.modules.intelligence.models import IntelligenceEvent

    fingerprint = digest(data.model_dump(mode="json"))
    await locked(db, ctx, f"business:{ctx.user_id}:{data.idempotency_key}")
    previous = await db.scalar(
        select(IntelligenceEvent).where(
            IntelligenceEvent.tenant_id == ctx.tenant_id,
            IntelligenceEvent.engagement_id == eid,
            IntelligenceEvent.created_by == ctx.user_id,
            IntelligenceEvent.kind == "business-action",
            IntelligenceEvent.body["idempotency_key"].astext == data.idempotency_key,
        )
    )
    if previous:
        if (
            previous.body["request_sha256"] != fingerprint
            or previous.body["use_case_id"] != identifier
        ):
            raise HTTPException(409, "Idempotency key payload differs")
        await intelligence.event(db, ctx, eid, previous.id, True)
        return audit.serialize(previous)
    dependencies = []
    contributors = {str(ctx.user_id)}
    if data.action == "refresh-source-bindings":
        from app.modules.audit_execution.schemas import RecordPatch
        from app.modules.jurisdictions.ae.source_bindings import resolve
        if identifier < 51 or not data.record_id or set(data.payload) != {"version"}:
            raise HTTPException(422, "Select a draft schedule and its expected version")
        paper = await audit.get_record(db, ctx, eid, data.record_id, mutable=True)
        if paper.kind != "working-papers" or (paper.body.get("advanced_input") or {}).get("use_case_id") != identifier or not paper.body.get("source_bindings"):
            raise HTTPException(422, "Select a source-bound case-specific draft")
        if paper.status not in {"IN_PROGRESS", "REVISED", "REVIEW_NOTES"}:
            raise HTTPException(409, "Approved inputs are preserved; independently reopen or prepare a replacement")
        schedule, bindings, receipts = await resolve(db, ctx, eid, paper.body, refresh=True)
        clean = {k:v for k,v in paper.body.items() if k not in {"review_cycle", "review_stage", "review_approvers"}}
        clean.update(advanced_input=schedule, source_bindings=bindings)
        updated = await audit.update(db, ctx, eid, paper.id, RecordPatch.model_validate(dict(version=data.payload["version"], reference=paper.reference, title=paper.title, body=clean)), request_id)
        output = dict(engine="approved-source-binding/1", record_id=updated["id"], version=updated["version"], source_bindings=receipts, approval="INDEPENDENT_REVIEW_REQUIRED", publication="NOT_POSTED_NOT_SENT_NOT_SUBMITTED")
        dependencies.append({"type":"record", "id":updated["id"], "version":updated["version"]})
    elif data.action == "compliance-calendar":
        from datetime import date

        from app.modules.jurisdictions.ae.compliance_calendar import assess as assess_calendar
        class CalendarScope(Strict):
            as_of: date
        if identifier != 46 or data.record_id:
            raise HTTPException(422, "Use case 46 and the authorized engagement calendar")
        calendar_scope=CalendarScope.model_validate(data.payload)
        output,dependencies=await assess_calendar(db,ctx,eid,calendar_scope.as_of)
    elif data.action == "file-readiness":
        if identifier not in {99, 100} or data.payload or data.record_id:
            raise HTTPException(
                422, "File-readiness uses the current authorized engagement population only"
            )
        rows = (
            await db.scalars(
                select(AuditRecord)
                .where(AuditRecord.tenant_id == ctx.tenant_id, AuditRecord.engagement_id == eid)
                .order_by(AuditRecord.id)
                .limit(2001)
            )
        ).all()
        if len(rows) > 2000:
            raise HTTPException(
                422,
                "File population exceeds the bounded 2000-record review; qualified queued assembly required",
            )
        from app.modules.lineage.working_papers import freshness

        stale = []
        for row in rows:
            await audit.get_record(db, ctx, eid, row.id, lock=False)
            dependencies.append({"type": "record", "id": str(row.id), "version": row.version})
            if row.kind == "working-papers" and await freshness(db, ctx, row) != "CURRENT":
                stale.append(str(row.id))
        checks = await audit.completion(db, ctx, eid)
        output = {
            "engine": "audit-file-readiness/1",
            "checks": checks,
            "stale_paper_ids": stale,
            "file_population_sha256": digest([[str(r.id), r.version, r.status] for r in rows]),
            "completion_sha256": digest(checks),
            "ready_for_professional_review": checks["ready"] and not stale,
            "file_sealed": False,
            "audit_opinion": None,
            "publication": "NOT_SIGNED_NOT_SENT_NOT_SUBMITTED",
        }
    elif data.action == "workbook-integrity":
        from starlette.concurrency import run_in_threadpool

        from app.modules.audit_analytics.workbooks import inspect
        from app.modules.audit_execution.access import engagement_permissions
        from app.modules.enterprise_ai.documents import latest_evidence
        from app.modules.lineage.storage import ObjectStore, hash_file

        if identifier != 97 or not data.record_id or data.payload:
            raise HTTPException(422, "Select case 97 and approved original XLSX evidence")
        await engagement_permissions(db, ctx, eid, "audit.testing.execute")
        proof, version = await latest_evidence(db, ctx, eid, data.record_id)
        if proof.kind != "evidence" or not version.filename.lower().endswith(".xlsx"):
            raise HTTPException(422, "Original clean approved XLSX evidence required")
        with ObjectStore().local(version.object_key, version.object_version) as path:
            if hash_file(path) != version.sha256:
                raise HTTPException(409, "Original workbook integrity differs")
            output = await run_in_threadpool(inspect, path.read_bytes())
        dependencies.append({"type": "record", "id": str(proof.id), "version": proof.version})
        dependencies.append(
            {
                "type": "evidence",
                "id": str(version.id),
                "record_id": str(proof.id),
                "number": version.number,
                "sha256": version.sha256,
            }
        )
        output.update(
            evidence_version_id=str(version.id),
            entity_id=str(eng.entity_id),
            period_id=str(eng.period_id) if eng.period_id else None,
        )
    elif data.action == "inspect-provenance":
        if identifier != 192 or not data.record_id or data.payload:
            raise HTTPException(422, "Select original evidence for case192")
        from app.modules.audit_execution.access import engagement_permissions
        from app.modules.jurisdictions.ae.provenance import assess as assess_provenance

        await engagement_permissions(db, ctx, eid, "audit.evidence.review")
        output, dependencies = await assess_provenance(db, ctx, eid, data.record_id)
    elif data.action in {"rule-impact", "firm-rule-impact"}:
        if identifier != 151 or not data.record_id or (data.action == "rule-impact" and data.payload):
            raise HTTPException(422, "Select an independently approved rule-change input paper")
        from app.modules.enterprise_ai.security import source as approved_impact_source
        from app.modules.jurisdictions.ae.advanced import Schedule
        from app.modules.jurisdictions.ae.rule_impact import assess as assess_rule_impact

        proof = await approved_impact_source(db, ctx, eid, data.record_id)
        plan = Schedule.model_validate(proof.body.get("advanced_input", {}))
        if plan.use_case_id != 151:
            raise HTTPException(422, "Input is not a rule-change plan")
        if not all(r["verified_change"] for r in plan.rows):
            raise HTTPException(409, "Verify the amendment and sources before impact assessment")
        for rid in {
            str(proof.id),
            *(r["old_source_id"] for r in plan.rows),
            *(r["new_source_id"] for r in plan.rows),
        }:
            item = await approved_impact_source(db, ctx, eid, uuid.UUID(rid))
            dependencies.append({"type": "record", "id": str(item.id), "version": item.version})
        if data.action == "firm-rule-impact":
            class ImpactScope(Strict):
                engagement_ids: list[uuid.UUID] = Field(min_length=1, max_length=30)
            selected_scope = ImpactScope.model_validate(data.payload)
            if len(set(selected_scope.engagement_ids)) != len(selected_scope.engagement_ids):
                raise HTTPException(422, "Duplicate engagement scope")
            from app.modules.jurisdictions.ae.rule_impact import assess_firm
            output = await assess_firm(db, ctx, eid, plan, selected_scope.engagement_ids)
        else:
            output = await assess_rule_impact(db, ctx, eid, plan)
    elif data.action == "advanced-review":
        from app.modules.audit_execution.access import engagement_permissions
        from app.modules.enterprise_ai.security import source as approved_source
        from app.modules.jurisdictions.ae.advanced import Schedule, calculate

        if identifier < 51 or not data.record_id or data.payload:
            raise HTTPException(
                422,
                "Select an approved case-specific schedule; runtime input overrides are forbidden",
            )
        await engagement_permissions(db, ctx, eid, "audit.testing.execute")
        proof = await approved_source(db, ctx, eid, data.record_id)
        if proof.kind != "working-papers" or not proof.body.get("advanced_input"):
            raise HTTPException(422, "Approved structured schedule workpaper required")
        contributors.add(str(proof.prepared_by))
        from app.modules.jurisdictions.ae.source_bindings import resolve
        bound, _, binding_receipts = await resolve(db, ctx, eid, proof.body)
        advanced_schedule = Schedule.model_validate(bound)
        if advanced_schedule.use_case_id != identifier:
            raise HTTPException(422, "Schedule belongs to a different use case")
        from app.db.models.platform import FinancialPeriod

        period = await db.get(FinancialPeriod, eng.period_id) if eng.period_id else None
        if not period or not (
            period.start_date
            <= advanced_schedule.period_start
            <= advanced_schedule.period_end
            <= period.end_date
        ):
            raise HTTPException(422, "Schedule must fit the engagement's reporting period")
        for engine, permission in {
            "E04": "vat.calculate",
            "E05": "tax.computation.prepare",
            "E06": "tax.computation.prepare",
            "E07": "tp.calculate",
            "E08": "dmtt.calculate",
            "E09": "ifrs.calculation.execute",
        }.items():
            if engine in case.engines:
                await engagement_permissions(db, ctx, eid, permission)
        for source_id in {
            str(proof.id),
            *(str(b["source_id"]) for b in proof.body.get("source_bindings", [])),
            str(advanced_schedule.policy.source_id),
            *(r["evidence_id"] for r in advanced_schedule.rows),
            *(
                str(value)
                for row in advanced_schedule.rows
                for key, value in row.items()
                if key.endswith("_source_id")
            ),
            *(
                str(v)
                for row in advanced_schedule.rows
                for key in ("supporting_sources", "contrary_sources")
                for v in row.get(key, [])
            ),
        }:
            evidence = await approved_source(db, ctx, eid, uuid.UUID(source_id))
            dependencies.append(
                {"type": "record", "id": str(evidence.id), "version": evidence.version}
            )
        from app.modules.jurisdictions.ae.continuation_controls import validate_parameters

        await validate_parameters(db, ctx, eid, advanced_schedule)
        output = {
            "engine": "uae-advanced-schedules",
            "results": calculate(advanced_schedule),
            "source_bindings": binding_receipts,
            "entity_id": str(eng.entity_id),
            "period_id": str(eng.period_id) if eng.period_id else None,
            "input_record_id": str(proof.id),
            "input_version": proof.version,
            "preparer_id": str(ctx.user_id),
            "input_assurance": "Independently approved supplied schedule; automatic source extraction/tie-out is not asserted",
        }
    elif data.action == "workflow":
        from app.modules.intelligence.jobs import submit
        from app.modules.intelligence.schemas import JobInput

        if not case.workflow:
            raise HTTPException(422, "This case has no shared workflow adapter")
        # The existing job schema validates each role, source ID, currency and population.
        job = await submit(
            db,
            ctx,
            eid,
            JobInput(
                operation="country-workflow", payload={**data.payload, "workflow": case.workflow}
            ),
            data.idempotency_key,
            request_id,
        )
        return {
            "job_id": str(job.id),
            "status": job.status,
            "execution_mode": "queued_deterministic_engine",
        }
    elif data.action == "historical-vat-errors":
        if identifier != 8 or not data.record_id:
            raise HTTPException(
                422, "Select historical VAT errors and approved original/corrected-period evidence"
            )
        from app.modules.audit_execution.access import engagement_permissions
        from app.modules.jurisdictions.ae.vat_errors import ErrorSchedule
        from app.modules.jurisdictions.ae.vat_errors import calculate as calculate_errors

        await engagement_permissions(db, ctx, eid, "vat.calculate")
        proof = await audit.get_record(db, ctx, eid, data.record_id, lock=False)
        if proof.kind not in {"vat-return", "evidence", "working-papers"}:
            raise HTTPException(
                422, "Choose an original filing/corrected-data evidence pack or VAT return record"
            )
        if proof.status not in {"APPROVED", "LOCKED"}:
            raise HTTPException(
                409, "Approved historical filing and corrected-data evidence required"
            )
        schedule = ErrorSchedule.model_validate(data.payload)
        output = {"engine": "vat-error-schedule", "results": calculate_errors(schedule)}
        dependencies.append({"type": "record", "id": str(proof.id), "version": proof.version})
    elif data.action == "prepare-readiness-pack":
        from app.modules.tax.connected import ConnectedInput, assess

        await audit.engagement(db, ctx, eid, "tax.computation.prepare", True)
        pack = await assess(db, ctx, eng, ConnectedInput.model_validate(data.payload), request_id)
        dependencies.append(intelligence.event_receipt(pack))
        output = {
            "id": str(pack.id),
            "kind": pack.kind,
            "completeness": pack.body["completeness"],
            "issues": pack.body["issues"],
            "filing_status": "NOT_SUBMITTED",
            "authority_assessment": "NOT_ESTABLISHED",
        }
    elif data.action == "request-approved-export":
        if not data.record_id:
            raise HTTPException(422, "Select an independently reviewed report or schedule")
        from app.modules.audit_execution.access import engagement_permissions

        await engagement_permissions(db, ctx, eid, "audit.export")
        export = await intelligence.event(db, ctx, eid, data.record_id, True)
        if export.body.get("review_status") != "REVIEWED":
            raise HTTPException(
                409,
                "Only independently reviewed current results may use this approved-export action",
            )
        dependencies.append(intelligence.event_receipt(export))
        output = {
            "id": str(export.id),
            "authorized_download_endpoint": f"/intelligence/engagements/{eid}/events/{export.id}/export",
            "meaning": "Download authorization only; the export endpoint rechecks permissions and produces the artifact",
            "accepted_filing": False,
        }
    elif data.action == "fx-review":
        if identifier != 45 or not data.record_id:
            raise HTTPException(422, "Select FX review and approved classification/rate evidence")
        from app.modules.audit_execution.access import engagement_permissions
        from app.modules.ifrs.fx import MonetaryBalance, closing_revaluation

        await engagement_permissions(db, ctx, eid, "ifrs.calculation.execute")
        evidence = await audit.get_record(db, ctx, eid, data.record_id, lock=False)
        if evidence.status not in {"APPROVED", "LOCKED"}:
            raise HTTPException(
                409, "Approved rate and monetary-item classification evidence required"
            )
        if set(data.payload) != {"balances", "rounding_precision"}:
            raise HTTPException(422, "Provide balances and rounding_precision only")
        balances = [MonetaryBalance.model_validate(row) for row in data.payload["balances"]]
        output = {
            "engine": "ifrs-fx",
            "results": closing_revaluation(balances, data.payload["rounding_precision"]),
            "input_assurance": "Supplied balances/rates linked to reviewed evidence; automated ledger tie-out is not asserted",
        }
        dependencies.append({"type": "record", "id": str(evidence.id), "version": evidence.version})
    elif data.action == "registration-exposure":
        if identifier != 1 or not data.record_id:
            raise HTTPException(422, "Select VAT registration and an approved effective rule")
        from app.modules.audit_execution.access import engagement_permissions
        from app.modules.jurisdictions.ae.registration import Exposure
        from app.modules.jurisdictions.ae.registration import calculate as calculate_registration
        from app.modules.vat import service as vat
        from app.modules.vat.schemas import Rule

        await engagement_permissions(db, ctx, eid, "vat.calculate")
        rule = await vat.record(db, ctx, eid, data.record_id, "rule", True)
        body = Rule.model_validate(vat.clean(rule.body))
        population = Exposure.model_validate(data.payload)
        vat.applicable(body, population.as_of)
        if body.category != "registration" or body.registration_parameters is None:
            raise HTTPException(
                409, "Approved registration parameters and source adoption are required"
            )
        # Each amount is tied to an authorized journal line or approved forecast evidence record.
        from app.modules.enterprise_ai.tools import journal_source

        seen_journals = set()
        for row in population.historical:
            line = await journal_source(db, ctx, eid, uuid.UUID(row.id))
            if line.functional_currency != "AED":
                raise HTTPException(
                    422,
                    "Registration exposure requires reviewed AED source values; other functional currencies need an approved conversion workstream",
                )
            if line.journal_id in seen_journals:
                raise HTTPException(
                    422,
                    "Select one reviewed net source line per journal to prevent debit/credit or tax-line double counting",
                )
            seen_journals.add(line.journal_id)
            if (
                line.posting_date != row.date
                or line.base_debit + line.base_credit != row.amount_aed
            ):
                raise HTTPException(422, "Registration amount/date differs from source ledger line")
            dependencies.append((await intelligence.snapshot(db, ctx, eng, line.snapshot_id))[1])
        for row in population.forecast:
            forecast = await audit.get_record(db, ctx, eid, uuid.UUID(row.id), lock=False)
            if forecast.status not in {"APPROVED", "LOCKED"}:
                raise HTTPException(409, "Approved forecast evidence required")
            dependencies.append(
                {"type": "record", "id": str(forecast.id), "version": forecast.version}
            )
        dependencies.append({"type": "record", "id": str(rule.id), "version": rule.version})
        output = {
            "engine": "vat-registration",
            "results": calculate_registration(population, body.registration_parameters),
            "rule_id": str(rule.id),
            "rule_version": rule.version,
        }
    elif data.action == "calculate":
        if not case.calculation or not data.record_id:
            raise HTTPException(422, "Select a supported case and its approved input record")
        record = await audit.get_record(db, ctx, eid, data.record_id, lock=False)
        expected = case.calculation.family + "-" + case.calculation.kind
        if record.kind != expected:
            raise HTTPException(422, f"Input must be an approved {expected} record")
        if record.status not in {"APPROVED", "LOCKED"}:
            raise HTTPException(409, "Independent input approval is required before calculation")
        family = case.calculation.family
        from app.modules.dmtt import service as dmtt
        from app.modules.ifrs import service as ifrs
        from app.modules.tax import service as tax
        from app.modules.tp import service as tp
        from app.modules.vat import service as vat

        handlers = {
            ("tax", "compute"): tax.compute,
            ("tax", "calculate"): tax.calculate_record,
            ("vat", "compute"): vat.compute,
            ("vat", "invoice"): vat.invoice_result,
            ("vat", "assessment"): vat.assess_record,
            ("ifrs", "calculate"): ifrs.calculate_record,
            ("ifrs", "financials"): ifrs.financials,
            ("ifrs", "consolidate"): ifrs.consolidate,
            ("tp", "calculate"): tp.calculate,
            ("dmtt", "compute"): dmtt.computation,
        }
        result = await handlers[(family, case.calculation.operation)](db, ctx, eid, record.id)
        if case.calculation.operation == "invoice":
            obj, _, value = result
            output = {
                "id": str(obj.id),
                "engine": "vat",
                "kind": "invoice-validation",
                "results": value,
                "review_status": "UNREVIEWED",
                "source_record_id": str(obj.id),
            }
        dependencies.append({"type": "record", "id": str(record.id), "version": record.version})
        if case.calculation.operation != "invoice":
            result_id = str(result.id) if hasattr(result, "id") else str(result.get("id", ""))
            if family != "dmtt" and result_id:
                getter = {"ifrs": ifrs.run, "tax": tax.run, "vat": vat.run, "tp": tp.get_run}[
                    family
                ]
                retained = await getter(db, ctx, eid, uuid.UUID(result_id))
                dependencies.append(
                    {
                        "type": "calculation",
                        "module": family,
                        "id": result_id,
                        "sha256": retained.sha256,
                    }
                )
            elif family == "dmtt":
                dependencies.append({"type": "dmtt", "id": result_id, "sha256": result.sha256})
            output = {
                "id": result_id,
                "engine": family,
                "kind": case.calculation.kind,
                "review_status": "UNREVIEWED",
                "source_record_id": str(record.id),
                "detail": module_url(case, eid),
                "publication": "NOT_FILED_NOT_POSTED",
            }
            values = result.body.get("results", {}) if family == "dmtt" else retained.results
            import json

            preview = serial(values)
            output["calculation_breakdown"] = (
                preview
                if len(json.dumps(preview)) <= 24000
                else {
                    "limitation": "Detailed schedule exceeds preview limit; open the retained run in the specialist module",
                    "available_sections": list(preview),
                }
            )
    else:
        # Only explicitly selected reversible draft types. Normal record validation and
        # reviewer separation remain authoritative; no arbitrary URL or function dispatch.
        kinds = {
            "draft-finding": "findings",
            "draft-workpaper": "working-papers",
            "draft-evidence-request": "requests",
            "draft-review-task": "review-notes",
            "draft-client-query": "requests",
        }
        kind = kinds.get(data.action)
        if data.action == "propose-adjustment":
            family = case.calculation.family if case.calculation else "ifrs"
            kind = (family if family in {"tax", "vat", "ifrs"} else "ifrs") + "-adjustment"
        if kind is None:
            raise HTTPException(422, "Unsupported action")
        draft = RecordInput.model_validate(data.payload)
        if identifier == 198 and kind == "working-papers":
            draft.body["factual_findings_only"] = True
            draft.body["conclusion"] = (
                "Agreed-upon procedures factual findings only; no audit opinion or assurance conclusion."
            )

        if kind == "working-papers":
            draft.body["inherit_source_permissions"] = True
            for reference in draft.body.get("sources", []):
                if reference["kind"] == "intelligence":
                    src = await intelligence.event(
                        db, ctx, eid, uuid.UUID(str(reference["id"])), True
                    )
                    dependencies.append(intelligence.event_receipt(src))
                elif reference["kind"] in {"record", "finding"}:
                    src = await audit.get_record(
                        db, ctx, eid, uuid.UUID(str(reference["id"])), lock=False
                    )
                    dependencies.append(
                        {"type": "record", "id": str(src.id), "version": src.version}
                    )
        if data.action == "draft-finding":
            if (identifier != 38 and identifier < 51) or not draft.body.get("sources"):
                raise HTTPException(422, "Finding workflow requires reviewed source exceptions")
            for field in ("condition", "criteria", "cause", "effect", "recommendation"):
                if not str(draft.body.get(field, "")).strip():
                    raise HTTPException(
                        422, f"Finding needs {field}; record unknown facts explicitly"
                    )
            for reference in draft.body["sources"]:
                if reference["kind"] == "intelligence":
                    source = await intelligence.event(
                        db, ctx, eid, uuid.UUID(reference["id"]), True
                    )
                    if source.body.get("review_status") != "REVIEWED":
                        raise HTTPException(409, "Independently reviewed source exception required")
                    dependencies.append(intelligence.event_receipt(source))
                elif reference["kind"] == "record":
                    source = await audit.get_record(
                        db, ctx, eid, uuid.UUID(reference["id"]), lock=False
                    )
                    if source.status not in {"APPROVED", "LOCKED"}:
                        raise HTTPException(409, "Approved source exception required")
                    dependencies.append(
                        {"type": "record", "id": str(source.id), "version": source.version}
                    )
                else:
                    raise HTTPException(
                        422, "Findings must cite reviewed records or reviewed engine exceptions"
                    )
        # Uploaded narrative cannot turn a draft into an approved journal or a sent message.
        result = await audit.create(db, ctx, eid, kind, draft, request_id)
        output = {
            "id": result["id"],
            "kind": kind,
            "status": result["status"],
            "sent": False,
            "posted": False,
            "filing_submitted": False,
        }
    advanced_contract_digest = None
    if identifier >= 51:
        from app.modules.jurisdictions.ae.advanced import contract_sha256

        advanced_contract_digest = contract_sha256()
    obj = await intelligence.append(
        db,
        ctx,
        eng,
        "business-action",
        {
            "use_case_id": identifier,
            "action": data.action,
            "idempotency_key": data.idempotency_key,
            "request_sha256": fingerprint,
            "case_catalogue_sha256": digest(MANIFEST),
            "shared_implementation_sha256": implementation_sha256(),
            "advanced_contract_sha256": advanced_contract_digest,
            "output": serial(output),
            "execution_mode": "governed_draft_creation"
            if data.action.startswith("draft-") or data.action == "propose-adjustment"
            else "deterministic_engine",
            "review_status": "UNVERIFIED",
            "professional_conclusion": None,
            "contributors": sorted(contributors),
        },
        dependencies,
        request_id,
    )
    return audit.serialize(obj)
