"use client";
import { useState } from "react";
import { useAPI, useAction } from "@/hooks/use-api";
import { Button } from "@/components/ui/primitives";

export type FieldBinding = {
  row_reference: string;
  field: string;
  source_id: string;
  source_version: number;
  path: (string | number)[];
  currency: string | null;
};
type Choice = { path: (string | number)[]; value: unknown };
function choices(
  value: unknown,
  path: (string | number)[] = [],
  out: Choice[] = [],
): Choice[] {
  if (path.length > 12 || out.length >= 500) return out;
  if (value !== null && typeof value === "object") {
    if (Array.isArray(value))
      value.slice(0, 100).forEach((v, i) => choices(v, [...path, i], out));
    else
      Object.entries(value).forEach(([k, v]) => choices(v, [...path, k], out));
  } else if (path.length) out.push({ path, value });
  return out;
}

export function UAEFirmImpact({
  eid,
  inputId,
  canRun,
  onResult,
}: {
  eid: string;
  inputId: string;
  canRun: boolean;
  onResult: (r: Record<string, unknown>) => void;
}) {
  const engagements = useAPI<{ items: { id: string; name: string }[] }>(
    "engagements?limit=100",
  );
  const action = useAction<Record<string, unknown>>();
  const [selected, setSelected] = useState<string[]>([eid]);
  const [error, setError] = useState("");
  return (
    <fieldset>
      <legend>Legal-change impact across UAE clients</legend>
      <p>
        Matches the verified old rule to exact adopted rule versions or
        identical reviewed source content in the engagements you select. Each
        engagement and affected item is authorized again when the result is
        read.
      </p>
      <label>
        Engagements to assess
        <select
          multiple
          value={selected}
          onChange={(e) =>
            setSelected(Array.from(e.target.selectedOptions, (o) => o.value))
          }
        >
          {engagements.data?.items.map((e) => (
            <option key={e.id} value={e.id}>
              {e.name}
            </option>
          ))}
        </select>
      </label>
      <Button
        disabled={
          !canRun ||
          !inputId ||
          !selected.length ||
          selected.length > 30 ||
          action.isPending
        }
        onClick={async () => {
          setError("");
          try {
            onResult(
              await action.mutateAsync({
                path: `ai/engagements/${eid}/use-cases/151/actions`,
                body: {
                  action: "firm-rule-impact",
                  record_id: inputId,
                  idempotency_key: crypto.randomUUID(),
                  payload: { engagement_ids: selected },
                },
              }),
            );
          } catch (e) {
            setError(e instanceof Error ? e.message : "Impact scan rejected");
          }
        }}
      >
        Assess selected UAE engagements
      </Button>
      {error && <p role="alert">{error}</p>}
    </fieldset>
  );
}
export function UAESourceBindings({
  eid,
  caseId,
  rows,
  fields,
  sources,
  onBind,
}: {
  eid: string;
  caseId: number;
  rows: Record<string, string>[];
  fields: { name: string; type: string }[];
  sources: { id: string; reference: string; status: string }[];
  onBind: (binding: FieldBinding, value: unknown) => void;
}) {
  const [rid, setRid] = useState("");
  const [target, setTarget] = useState("");
  const [field, setField] = useState("");
  const [path, setPath] = useState("");
  const [money, setMoney] = useState(false);
  const [currency, setCurrency] = useState("AED");
  const source = useAPI<{ body: Record<string, unknown>; version: number }>(
    `ai/engagements/${eid}/use-cases/${caseId}/source-records/${rid}`,
    !!rid,
  );
  const options = choices(source.data?.body ?? {});
  const chosen = options.find((o) => JSON.stringify(o.path) === path);
  return (
    <fieldset>
      <legend>Populate a field from approved evidence</legend>
      <p>
        Select the reviewed source field. The saved mapping retains the source
        version and blocks calculation if that value changes.
      </p>
      <label>
        Target row
        <select value={target} onChange={(e) => setTarget(e.target.value)}>
          <option value="">Select a row reference</option>
          {rows
            .filter((r) => r.reference)
            .map((r) => (
              <option key={r.reference} value={r.reference}>
                {r.reference}
              </option>
            ))}
        </select>
      </label>
      <label>
        Target field
        <select value={field} onChange={(e) => setField(e.target.value)}>
          <option value="">Select a field</option>
          {fields
            .filter(
              (f) =>
                !["u", "v", "c", "l"].includes(f.type) &&
                !f.name.endsWith("_source_id"),
            )
            .map((f) => (
              <option key={f.name} value={f.name}>
                {f.name.replaceAll("_", " ")}
              </option>
            ))}
        </select>
      </label>
      <label>
        Approved source
        <select
          value={rid}
          onChange={(e) => {
            setRid(e.target.value);
            setPath("");
          }}
        >
          <option value="">Select approved evidence</option>
          {sources
            .filter((s) => ["APPROVED", "LOCKED"].includes(s.status))
            .map((s) => (
              <option key={s.id} value={s.id}>
                {s.reference}
              </option>
            ))}
        </select>
      </label>
      <label>
        Source field
        <select value={path} onChange={(e) => setPath(e.target.value)}>
          <option value="">Select an observed source value</option>
          {options.map((o) => (
            <option key={JSON.stringify(o.path)} value={JSON.stringify(o.path)}>
              {o.path.join(" / ")} · {String(o.value).slice(0, 100)}
            </option>
          ))}
        </select>
      </label>
      {source.error && (
        <p role="alert">Source unavailable or outside your authorized scope.</p>
      )}
      <label>
        <input
          type="checkbox"
          checked={money}
          onChange={(e) => setMoney(e.target.checked)}
        />
        This field is a monetary amount
      </label>
      {money && (
        <label>
          Source currency
          <input
            value={currency}
            maxLength={3}
            onChange={(e) => setCurrency(e.target.value.toUpperCase())}
          />
        </label>
      )}
      <Button
        disabled={
          !target || !field || !chosen || !source.data || !!source.error
        }
        onClick={() => {
          if (chosen && source.data)
            onBind(
              {
                row_reference: target,
                field,
                source_id: rid,
                source_version: source.data.version,
                path: chosen.path,
                currency: money ? currency : null,
              },
              chosen.value,
            );
        }}
      >
        Use approved value
      </Button>
    </fieldset>
  );
}

export function UAEComplianceCalendar({
  eid,
  canRun,
  onResult,
}: {
  eid: string;
  canRun: boolean;
  onResult: (r: Record<string, unknown>) => void;
}) {
  const [asOf, setAsOf] = useState("");
  const [error, setError] = useState("");
  const action = useAction<Record<string, unknown>>();
  return (
    <fieldset>
      <legend>UAE compliance and evidence calendar</legend>
      <p>
        Combines your authorized GRC obligations, reviewed tax deadlines and
        evidence requests. Legal applicability and unresolved dates remain
        visible for review.
      </p>
      <label>
        Calendar assessment date
        <input
          type="date"
          value={asOf}
          onChange={(e) => setAsOf(e.target.value)}
        />
      </label>
      <Button
        disabled={!canRun || !asOf || action.isPending}
        onClick={async () => {
          setError("");
          try {
            onResult(
              await action.mutateAsync({
                path: `ai/engagements/${eid}/use-cases/46/actions`,
                body: {
                  action: "compliance-calendar",
                  idempotency_key: crypto.randomUUID(),
                  payload: { as_of: asOf },
                },
              }),
            );
          } catch (e) {
            setError(e instanceof Error ? e.message : "Calendar unavailable");
          }
        }}
      >
        Build authorized compliance calendar
      </Button>
      {error && <p role="alert">{error}</p>}
    </fieldset>
  );
}
