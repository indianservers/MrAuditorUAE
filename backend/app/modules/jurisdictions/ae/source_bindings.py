"""Declarative approved-record field bindings. Paths select data; they never execute it."""

import copy
import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr


class SourceBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row_reference: str = Field(min_length=1, max_length=2000)
    field: str = Field(min_length=1, max_length=100)
    source_id: uuid.UUID
    source_version: int = Field(strict=True, ge=1)
    path: list[
        Annotated[StrictStr, Field(min_length=1, max_length=200)]
        | Annotated[StrictInt, Field(ge=0)]
    ] = Field(min_length=1, max_length=12)
    currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")


def selected(body, path):
    value = body
    for part in path:
        if isinstance(part, str) and isinstance(value, dict) and part in value:
            value = value[part]
        elif (
            isinstance(part, int)
            and not isinstance(part, bool)
            and isinstance(value, list)
            and part < len(value)
        ):
            value = value[part]
        else:
            raise ValueError("Bound source path does not exist; source changes require remapping")
    return copy.deepcopy(value)


def materialize(schedule, bindings, records, *, refresh=False):
    """Pure bounded mapping with canonical typed equality, not fuzzy extraction."""
    from .advanced import ROW_MODELS, Schedule
    from .advanced_specs import spec

    data = copy.deepcopy(schedule)
    row_index = {r["reference"]: r for r in data["rows"]}
    fields = {f["name"]: f["type"] for f in spec(data["use_case_id"])["fields"]}
    seen = set()
    receipts = []
    updated = []
    for raw in bindings:
        binding = SourceBinding.model_validate(raw)
        target = (binding.row_reference, binding.field)
        if target in seen:
            raise ValueError("Duplicate field binding")
        seen.add(target)
        if (
            binding.row_reference not in row_index
            or binding.field not in fields
            or binding.field.endswith("_source_id")
            or fields[binding.field] in {"u", "v"}
        ):
            raise ValueError(
                "Bind declared data fields only; protected identities cannot be remapped"
            )
        record = records[str(binding.source_id)]
        if not refresh and record.version != binding.source_version:
            raise HTTPException(409, "Bound source version changed; refresh an eligible draft")
        if binding.currency and binding.currency != data["currency"]:
            raise ValueError(
                "Use an approved currency-conversion schedule before binding foreign money"
            )
        context = record.body
        observed = set()
        for part in [*binding.path, None]:
            if isinstance(context, dict):
                currencies = {
                    context[k]
                    for k in ("currency", "functional_currency", "presentation_currency")
                    if isinstance(context.get(k), str)
                }
                if currencies:
                    observed = currencies
            if part is None:
                break
            if isinstance(context, dict) and isinstance(part, str):
                context = context.get(part)
            elif isinstance(context, list) and isinstance(part, int) and part < len(context):
                context = context[part]
            else:
                break
        if binding.currency and observed and observed != {binding.currency}:
            raise ValueError(
                "Declared bound currency differs from or is ambiguous in the source currency context"
            )
        value = selected(record.body, binding.path)

        def decimal_transport(item):
            if isinstance(item, float):
                raise ValueError(
                    "Bound financial values require reviewed decimal strings, not binary floating point"
                )
            if isinstance(item, dict):
                for child in item.values():
                    decimal_transport(child)
            elif isinstance(item, list):
                for child in item:
                    decimal_transport(child)

        decimal_transport(value)
        row = row_index[binding.row_reference]
        proposed = {**row, binding.field: value}
        model = ROW_MODELS[data["use_case_id"]]
        parsed = model.model_validate(proposed).model_dump(mode="json")
        if not refresh:
            existing = model.model_validate(row).model_dump(mode="json")
            left, right = existing[binding.field], parsed[binding.field]
            if fields[binding.field] in {"n", "d"}:
                left, right = Decimal(left), Decimal(right)
            if left != right:
                raise ValueError("Schedule value differs from its approved bound source")
        row[binding.field] = parsed[binding.field]
        updated.append(
            binding.model_copy(update={"source_version": record.version}).model_dump(mode="json")
        )
        receipts.append(
            dict(
                row_reference=binding.row_reference,
                field=binding.field,
                source_id=str(record.id),
                source_version=record.version,
                path=binding.path,
            )
        )
    validated = Schedule.model_validate(data).model_dump(mode="json")
    return validated, updated, receipts


async def resolve(db, ctx, eid, body, *, refresh=False):
    from app.modules.enterprise_ai.security import source

    bindings = body.get("source_bindings") or []
    if not bindings:
        return body.get("advanced_input"), [], []
    records = {}
    for binding in bindings:
        rid = str(binding["source_id"])
        if rid not in records:
            records[rid] = await source(db, ctx, eid, uuid.UUID(rid))
    try:
        return materialize(body["advanced_input"], bindings, records, refresh=refresh)
    except (ValueError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from None


async def refresh_eligible_draft(db, ctx, paper, request_id):
    """An approved source revision may refresh declared mappings, never approved papers."""
    if paper.status not in {"IN_PROGRESS", "REVISED", "REVIEW_NOTES"} or not paper.body.get(
        "source_bindings"
    ):
        return False
    from app.modules.audit_execution import service as audit
    from app.modules.audit_execution.access import engagement_permissions
    from app.modules.audit_execution.schemas import RecordPatch
    from app.modules.enterprise_ai.business import case_scope

    try:
        async with db.begin_nested():
            case_id = paper.body["advanced_input"]["use_case_id"]
            await case_scope(db, ctx, paper.engagement_id, case_id, "ai.workflow.run")
            await engagement_permissions(db, ctx, paper.engagement_id, "audit.testing.execute")
            schedule, bindings, _ = await resolve(
                db, ctx, paper.engagement_id, paper.body, refresh=True
            )
            if bindings == paper.body["source_bindings"]:
                return False
            body = {
                k: v
                for k, v in paper.body.items()
                if k not in {"review_cycle", "review_stage", "review_approvers"}
            }
            body.update(advanced_input=schedule, source_bindings=bindings)
            await audit.update(
                db,
                ctx,
                paper.engagement_id,
                paper.id,
                RecordPatch.model_validate(
                    dict(
                        reference=paper.reference,
                        title=paper.title,
                        body=body,
                        version=paper.version,
                    )
                ),
                request_id,
            )
            return True
    except HTTPException as exc:
        if exc.status_code in {403, 404, 409, 422}:
            return False
        raise
