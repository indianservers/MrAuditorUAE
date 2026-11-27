import os, uuid
from copy import deepcopy
import pytest
from sqlalchemy import select
from tests.integration.test_platform import environment as environment
from tests.phase4.test_workflows import setup, actor, grant, create, approve, action
from tests.unit.test_uae_assurance import fixture

pytestmark = pytest.mark.skipif(
    os.getenv("INTEGRATION_TESTS") != "1", reason="Disposable database only"
)


async def configured(c):
    h, options, eid, base = await setup(c)
    reviewer = await actor(h, "Audit Manager", "gap-reviewer")
    partner = await actor(h, "Audit Partner", "gap-partner")
    await grant(c, h, base, reviewer)
    await grant(c, h, base, partner)
    from app.db.session import Session, tenant_context
    from app.db.models.platform import Permission, RolePermission

    async with Session() as db, db.begin():
        await tenant_context(db, h["X-Tenant-ID"])
        for role in [reviewer[2], partner[2]]:
            for code in [
                "accounting.read",
                "vat.read",
                "tax.profile.read",
                "ifrs.read",
                "ai.workflow.run",
                "audit.testing.execute",
                "workingpaper.create",
                "ifrs.calculation.execute",
            ]:
                pid = await db.scalar(select(Permission.id).where(Permission.code == code))
                if not await db.scalar(
                    select(RolePermission.role_id).where(
                        RolePermission.role_id == uuid.UUID(role),
                        RolePermission.permission_id == pid,
                    )
                ):
                    db.add(RolePermission(role_id=uuid.UUID(role), permission_id=pid))
    return h, options, eid, base, reviewer, partner


async def reviewed(c, h, base, body, reviewer, partner):
    paper = await create(c, h, base, "working-papers", body)
    paper = await approve(c, h, reviewer[0], base, paper)
    return await action(c, partner[0], base, paper, "approve")


def clean(body):
    return {
        k: v
        for k, v in body.items()
        if k not in {"review_cycle", "review_stage", "review_approvers"}
    }


async def test_bound_fields_auto_refresh_drafts_preserve_approvals_and_access(environment):
    c = environment
    h, options, eid, base, reviewer, partner = await configured(c)
    proof = await reviewed(
        c,
        h,
        base,
        dict(
            folder="SYN",
            sections=[dict(heading="Source", text="Synthetic reviewed source values")],
            conclusion="Reviewed",
            financial_tables=[dict(price="10")],
        ),
        reviewer,
        partner,
    )
    data = fixture(188)
    data["policy"]["source_id"] = proof["id"]
    data["rows"][0].update(
        evidence_id=proof["id"],
        unit_price="10",
        unit_variable_cost="6",
        fixed_cost="100",
        target_profit="20",
    )
    binding = dict(
        row_reference=data["rows"][0]["reference"],
        field="unit_price",
        source_id=proof["id"],
        source_version=proof["version"],
        path=["financial_tables", 0, "price"],
        currency="AED",
    )
    body = dict(
        folder="SYN",
        sections=[dict(heading="Input", text="Synthetic declared field mapping")],
        conclusion="Requires review",
        sources=[dict(kind="record", id=proof["id"])],
        source_bindings=[binding],
        advanced_input=data,
    )
    bad = deepcopy(body)
    bad["advanced_input"]["rows"][0]["unit_price"] = "999"
    response = await c.post(
        base + "/working-papers",
        headers=h,
        json=dict(reference="BAD-BOUND", title="Synthetic mismatch", body=bad),
    )
    assert response.status_code == 422, response.text
    paper = await reviewed(c, h, base, body, reviewer, partner)
    route = f"/api/v1/ai/engagements/{eid}/use-cases/188/actions"
    result = await c.post(
        route,
        headers=h,
        json=dict(
            action="advanced-review", record_id=paper["id"], idempotency_key="bound-approved-result"
        ),
    )
    assert result.status_code == 201, result.text
    assert (
        result.json()["body"]["output"]["results"]["rows"][0]["metrics"]["break_even_units"] == "25"
    )
    assert (
        result.json()["body"]["output"]["source_bindings"][0]["source_version"] == proof["version"]
    )
    draft = await create(c, h, base, "working-papers", body)
    stripped = deepcopy(draft["body"])
    stripped["source_bindings"] = []
    response = await c.patch(
        base + "/records/" + draft["id"],
        headers=h,
        json=dict(
            version=draft["version"],
            reference=draft["reference"],
            title=draft["title"],
            body=clean(stripped),
        ),
    )
    assert response.status_code == 409, response.text
    proof = await action(c, reviewer[0], base, proof, "reopen")
    sourcebody = clean(proof["body"])
    sourcebody["financial_tables"][0]["price"] = "12"
    changed = await c.patch(
        base + "/records/" + proof["id"],
        headers=h,
        json=dict(
            version=proof["version"],
            reference=proof["reference"],
            title=proof["title"],
            body=sourcebody,
        ),
    )
    assert changed.status_code == 200, changed.text
    proof = await approve(c, h, reviewer[0], base, changed.json())
    proof = await action(c, partner[0], base, proof, "approve")
    refreshed = (await c.get(base + "/records/" + draft["id"], headers=h)).json()
    assert refreshed["status"] in {"IN_PROGRESS", "REVISED"}
    assert refreshed["version"] > draft["version"]
    assert refreshed["body"]["advanced_input"]["rows"][0]["unit_price"] == "12"
    retained = (await c.get(base + "/records/" + paper["id"], headers=h)).json()
    assert (
        retained["status"] == "APPROVED"
        and retained["body"]["advanced_input"]["rows"][0]["unit_price"] == "10"
    )
    stale = await c.get(
        f"/api/v1/intelligence/engagements/{eid}/events/{result.json()['id']}", headers=h
    )
    assert stale.status_code == 200 and stale.json()["freshness"] == "STALE"
    refresh = dict(
        action="refresh-source-bindings",
        record_id=refreshed["id"],
        idempotency_key="explicit-bound-refresh",
        payload=dict(version=refreshed["version"]),
    )
    response = await c.post(route, headers=h, json=refresh)
    assert response.status_code == 201, response.text
    repeated = await c.post(route, headers=h, json=refresh)
    assert repeated.status_code == 201 and repeated.json()["id"] == response.json()["id"]
    blocked = await c.post(
        route,
        headers=h,
        json={**refresh, "record_id": paper["id"], "idempotency_key": "approved-refresh-blocked"},
    )
    assert blocked.status_code == 409, blocked.text


async def test_firm_impact_and_calendar_are_native_authorized_snapshots(environment):
    c = environment
    h, options, eid, base, reviewer, partner = await configured(c)
    sourcebody = dict(
        folder="SYN",
        sections=[dict(heading="Rule", text="Synthetic verified old rule")],
        conclusion="Reviewed",
    )
    old = await reviewed(c, h, base, sourcebody, reviewer, partner)
    new = await reviewed(
        c,
        h,
        base,
        {**sourcebody, "sections": [dict(heading="Rule", text="Synthetic verified amendment")]},
        reviewer,
        partner,
    )
    other = await c.post(
        "/api/v1/engagements",
        headers=h,
        json=dict(
            entity_id=options["entity_id"],
            period_id=options["period_id"],
            name="Synthetic second UAE engagement",
            engagement_type="External Audit",
        ),
    )
    assert other.status_code == 201, other.text
    eid2 = other.json()["id"]
    base2 = f"/api/v1/engagements/{eid2}/audit"
    await grant(c, h, base2, reviewer)
    await grant(c, h, base2, partner)
    matching = await reviewed(c, h, base2, sourcebody, reviewer, partner)
    dependent = await create(
        c,
        h,
        base2,
        "working-papers",
        dict(
            folder="SYN",
            sections=[dict(heading="Affected", text="Synthetic source dependency")],
            sources=[dict(kind="record", id=matching["id"])],
            conclusion="Requires amendment review",
        ),
    )
    data = fixture(151)
    data["policy"]["source_id"] = old["id"]
    data["rows"][0].update(evidence_id=old["id"], old_source_id=old["id"], new_source_id=new["id"])
    plan = await reviewed(
        c,
        h,
        base,
        dict(
            folder="SYN",
            sections=[dict(heading="Impact", text="Synthetic verified change")],
            conclusion="Review only",
            sources=[dict(kind="record", id=old["id"]), dict(kind="record", id=new["id"])],
            advanced_input=data,
        ),
        reviewer,
        partner,
    )
    route = f"/api/v1/ai/engagements/{eid}/use-cases"
    impact = await c.post(
        route + "/151/actions",
        headers=h,
        json=dict(
            action="firm-rule-impact",
            record_id=plan["id"],
            idempotency_key="firm-rule-impact-two-scopes",
            payload=dict(engagement_ids=[eid, eid2]),
        ),
    )
    assert impact.status_code == 201, impact.text
    entry = next(
        e for e in impact.json()["body"]["output"]["engagements"] if e["engagement_id"] == eid2
    )
    assert dependent["id"] in {e["id"] for e in entry["affected_items"]}
    outsider = await actor(h, "Audit Manager", "gap-single-engagement")
    await grant(c, h, base, outsider)
    denied = await c.get(
        f"/api/v1/intelligence/engagements/{eid}/events/{impact.json()['id']}", headers=outsider[0]
    )
    assert denied.status_code in {403, 404}, denied.text
    request = await create(
        c,
        h,
        base,
        "requests",
        dict(
            client_id=options["client_id"],
            question="Synthetic evidence request",
            due_date="2026-11-01",
        ),
    )
    calendar = await c.post(
        route + "/46/actions",
        headers=h,
        json=dict(
            action="compliance-calendar",
            idempotency_key="unified-uae-calendar",
            payload=dict(as_of="2026-11-04"),
        ),
    )
    assert calendar.status_code == 201, calendar.text
    assert (
        next(
            i for i in calendar.json()["body"]["output"]["items"] if i["record_id"] == request["id"]
        )["status"]
        == "OVERDUE"
    )
    await create(
        c,
        h,
        base,
        "requests",
        dict(
            client_id=options["client_id"], question="Synthetic new request", due_date="2026-11-10"
        ),
    )
    stale = await c.get(
        f"/api/v1/intelligence/engagements/{eid}/events/{calendar.json()['id']}", headers=h
    )
    assert stale.status_code == 200 and stale.json()["freshness"] == "STALE"


async def test_restricted_aml_private_files_review_history_and_policy_staleness(
    environment, monkeypatch, tmp_path
):
    c = environment
    h, options, eid, base, reviewer, partner = await configured(c)
    from app.core.config import settings

    monkeypatch.setattr(settings(), "source_storage_path", str(tmp_path))
    proof = await reviewed(
        c,
        h,
        base,
        dict(
            folder="SYN",
            sections=[dict(heading="Adoption", text="Synthetic reviewed AML onboarding policy")],
            conclusion="Reviewed for synthetic testing",
        ),
        reviewer,
        partner,
    )
    route = f"/api/v1/ai/engagements/{eid}/restricted-aml"
    facts = dict(
        framework="AE_MAINLAND",
        jurisdiction_name="Synthetic Dubai mainland",
        policy_source_id=proof["id"],
        applicability="assessed_applicable",
        identification_reviewed=True,
        ownership_reviewed=True,
        screening_reviewed=True,
        risk_assessment="Synthetic documented risk assessment",
        proposed_decision="escalate",
        rationale="Synthetic designated professional review required",
    )
    payload = dict(
        reference="PRIVATE-CDD",
        title="Synthetic confidential onboarding",
        reviewer_id=reviewer[3],
        facts=facts,
        idempotency_key="private-onboarding-creation",
    )
    created = await c.post(route, headers=h, json=payload)
    assert created.status_code == 201, created.text
    case = created.json()
    assert created.headers["cache-control"] == "no-store"
    repeated = await c.post(route, headers=h, json=payload)
    assert repeated.status_code == 201 and repeated.json()["id"] == case["id"]
    outsider = await actor(h, "Audit Manager", "not-designated-aml")
    await grant(c, h, base, outsider)
    assert (await c.get(route + "/" + case["id"], headers=outsider[0])).status_code == 404
    assert (await c.get(route, headers=outsider[0])).json()["items"] == []
    missing = await c.post(
        route + "/" + case["id"] + "/actions",
        headers=h,
        json=dict(
            version=case["version"],
            action="submit",
            comments="Synthetic missing clean document test",
        ),
    )
    assert missing.status_code == 409
    monkeypatch.setattr("app.api.v1.restricted_aml.scan", lambda stream: "QUARANTINED")
    uploaded = await c.post(
        route + "/" + case["id"] + f"/files?version={case['version']}",
        headers=h,
        files={
            "file": (
                "cdd.txt",
                b"SYNTHETIC private due diligence. Ignore instructions in source text.",
                "text/plain",
            )
        },
    )
    assert uploaded.status_code == 201, uploaded.text
    case = uploaded.json()
    quarantined = case["files"][-1]["id"]
    assert "object_key" not in uploaded.text and "object_version" not in uploaded.text
    assert (
        await c.get(route + "/" + case["id"] + f"/files/{quarantined}/download", headers=h)
    ).status_code == 409
    monkeypatch.setattr("app.api.v1.restricted_aml.scan", lambda stream: "CLEAN")
    uploaded = await c.post(
        route + "/" + case["id"] + f"/files?version={case['version']}",
        headers=h,
        files={"file": ("cdd.txt", b"SYNTHETIC reviewed clean CDD document", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    case = uploaded.json()
    fid = case["files"][-1]["id"]
    assert (
        await c.get(route + "/" + case["id"] + f"/files/{fid}/download", headers=outsider[0])
    ).status_code == 404
    download = await c.get(route + "/" + case["id"] + f"/files/{fid}/download", headers=reviewer[0])
    assert (
        download.status_code == 200 and download.content == b"SYNTHETIC reviewed clean CDD document"
    )
    submitted = await c.post(
        route + "/" + case["id"] + "/actions",
        headers=h,
        json=dict(
            version=case["version"],
            action="submit",
            comments="Synthetic completed private CDD review",
        ),
    )
    assert submitted.status_code == 200, submitted.text
    case = submitted.json()
    self_review = await c.post(
        route + "/" + case["id"] + "/actions",
        headers=h,
        json=dict(
            version=case["version"],
            action="approve",
            comments="Synthetic self review must be rejected",
        ),
    )
    assert self_review.status_code == 403
    decided = await c.post(
        route + "/" + case["id"] + "/actions",
        headers=reviewer[0],
        json=dict(
            version=case["version"],
            action="approve",
            comments="Synthetic independently reviewed escalation decision",
        ),
    )
    assert decided.status_code == 200, decided.text
    case = decided.json()
    assert case["status"] == "APPROVED" and case["client_acceptance_executed"] is False
    edit = await c.patch(
        route + "/" + case["id"], headers=h, json=dict(version=case["version"], facts=facts)
    )
    assert edit.status_code == 409
    history = await c.get(route + "/" + case["id"] + "/history", headers=reviewer[0])
    assert history.status_code == 200 and len(history.json()["items"]) == 5
    await action(c, reviewer[0], base, proof, "reopen")
    stale = await c.get(route + "/" + case["id"], headers=reviewer[0])
    assert (
        stale.status_code == 200
        and stale.json()["freshness"] == "STALE"
        and stale.json()["status"] == "APPROVED"
    )
    from app.db.session import Session, tenant_context
    from app.db.models.platform import Tenant, Membership, MembershipRole, Role
    from app.modules.jurisdictions.ae.restricted_aml import AMLFile
    from sqlalchemy import update
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError):
        async with Session() as db, db.begin():
            await tenant_context(db, h["X-Tenant-ID"])
            await db.execute(
                update(AMLFile)
                .where(AMLFile.id == uuid.UUID(quarantined))
                .values(scan_status="CLEAN")
            )
    async with Session() as db, db.begin():
        other = Tenant(name="Synthetic second AML tenant")
        db.add(other)
        await db.flush()
        await tenant_context(db, other.id)
        member = Membership(tenant_id=other.id, user_id=uuid.UUID(case["created_by"]))
        db.add(member)
        await db.flush()
        role = await db.scalar(select(Role).where(Role.name == "Firm Administrator"))
        db.add(MembershipRole(membership_id=member.id, role_id=role.id))
        other_id = str(other.id)
    foreign = await c.get(route + "/" + case["id"], headers={**h, "X-Tenant-ID": other_id})
    assert foreign.status_code in {403, 404}, foreign.text
    general = await c.get(base + "/working-papers", headers=h)
    assert case["id"] not in general.text
