"use client";
import { useState } from "react";
import { useAPI, useAction, useCan } from "@/hooks/use-api";
import { apiResponse } from "@/lib/api/client";
import { useScope } from "@/stores/workspace";
import { Button, ErrorState } from "@/components/ui/primitives";
import { BusinessEvidenceFacts } from "./business-evidence-facts";
type Facts = {
  framework: string;
  jurisdiction_name: string;
  policy_source_id: string;
  applicability: string;
  identification_reviewed: boolean;
  ownership_reviewed: boolean;
  screening_reviewed: boolean;
  risk_assessment: string;
  proposed_decision: string;
  rationale: string;
};
type Case = {
  id: string;
  reference: string;
  title: string;
  status: string;
  version: number;
  freshness: string;
  can_prepare: boolean;
  can_decide: boolean;
  facts: Facts;
  files: {
    id: string;
    filename: string;
    number: number;
    scan_status: string;
  }[];
};
const empty: Facts = {
  framework: "",
  jurisdiction_name: "",
  policy_source_id: "",
  applicability: "unresolved",
  identification_reviewed: false,
  ownership_reviewed: false,
  screening_reviewed: false,
  risk_assessment: "",
  proposed_decision: "unresolved",
  rationale: "",
};
export function UAERestrictedAML({
  eid,
  sources,
}: {
  eid: string;
  sources: { id: string; reference: string; status: string }[];
}) {
  const base = `ai/engagements/${eid}/restricted-aml`;
  const tenant = useScope((s) => s.tenant);
  const cases = useAPI<{ items: Case[] }>(base, true, true);
  const team = useAPI<{
    items: { user_id: string; email: string; active: boolean }[];
  }>(`engagements/${eid}/audit/team`);
  const action = useAction<Case>();
  const canRun = useCan("ai.workflow.run");
  const canUpload = useCan("audit.evidence.upload");
  const [selected, setSelected] = useState("");
  const [editing, setEditing] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [facts, setFacts] = useState<Facts>({ ...empty });
  const [reference, setReference] = useState("");
  const [title, setTitle] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [comments, setComments] = useState("");
  const [file, setFile] = useState<File>();
  const [error, setError] = useState<Error>();
  const current = cases.data?.items.find((c) => c.id === selected);
  function fact(key: keyof Facts, value: string | boolean) {
    setFacts((f) => ({ ...f, [key]: value }));
  }
  async function perform(path: string, body: unknown, method = "POST") {
    setError(undefined);
    try {
      const value = await action.mutateAsync({ path, body, method });
      setSelected(value.id);
      setEditing(false);
      await cases.refetch();
    } catch (e) {
      setError(
        e instanceof Error ? e : new Error("Restricted action rejected"),
      );
    }
  }
  if (cases.error) return <ErrorState error={cases.error} />;
  if (cases.isLoading)
    return <p>Loading authorized private onboarding cases…</p>;
  if (selected && !current)
    return <p>Selected private case is unavailable or refreshing.</p>;
  return (
    <section aria-label="Restricted UAE AML onboarding">
      <h3>Private onboarding due diligence</h3>
      <p>
        Only the preparer and designated reviewer can read these cases and
        attachments. Decisions record professional review; client acceptance,
        external screening and regulatory submissions require their own
        authorized processes.
      </p>
      <label>
        Private case
        <select
          value={selected}
          onChange={(e) => {
            setSelected(e.target.value);
            setEditing(false);
            setShowHistory(false);
            setFacts({ ...empty });
          }}
        >
          <option value="">Prepare a new restricted case</option>
          {cases.data?.items.map((c) => (
            <option key={c.id} value={c.id}>
              {c.reference} · {c.status}
            </option>
          ))}
        </select>
      </label>
      {(!current || editing) && (
        <fieldset>
          <legend>
            {editing ? "Revise returned facts" : "Prepare restricted facts"}
          </legend>
          {!editing && (
            <>
              <label>
                Private reference
                <input
                  value={reference}
                  onChange={(e) => setReference(e.target.value)}
                />
              </label>
              <label>
                Private title
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </label>
              <label>
                Designated independent reviewer
                <select
                  value={reviewer}
                  onChange={(e) => setReviewer(e.target.value)}
                >
                  <option value="">Select an assigned reviewer</option>
                  {Array.from(
                    new Map(
                      (team.data?.items ?? [])
                        .filter((m) => m.active && m.user_id)
                        .map((m) => [m.user_id, m]),
                    ).values(),
                  ).map((m) => (
                    <option key={m.user_id} value={m.user_id}>
                      {m.email}
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}
          <label>
            AML jurisdiction framework
            <select
              value={facts.framework}
              onChange={(e) => fact("framework", e.target.value)}
            >
              <option value="">Select the reviewed framework</option>
              {["AE_MAINLAND", "DIFC", "ADGM", "FREE_ZONE_SPECIFIC"].map(
                (v) => (
                  <option key={v}>{v}</option>
                ),
              )}
            </select>
          </label>
          <label>
            AML named jurisdiction
            <input
              value={facts.jurisdiction_name}
              onChange={(e) => fact("jurisdiction_name", e.target.value)}
            />
          </label>
          <label>
            Adopted onboarding policy
            <select
              value={facts.policy_source_id}
              onChange={(e) => fact("policy_source_id", e.target.value)}
            >
              <option value="">Select an independently approved source</option>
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
            Reviewed applicability
            <select
              value={facts.applicability}
              onChange={(e) => fact("applicability", e.target.value)}
            >
              {[
                "unresolved",
                "assessed_applicable",
                "assessed_not_applicable",
              ].map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          {(
            [
              "identification_reviewed",
              "ownership_reviewed",
              "screening_reviewed",
            ] as const
          ).map((k) => (
            <label key={k}>
              <input
                type="checkbox"
                checked={facts[k]}
                onChange={(e) => fact(k, e.target.checked)}
              />
              {k.replaceAll("_", " ")}
            </label>
          ))}
          <label>
            Private risk assessment
            <textarea
              value={facts.risk_assessment}
              onChange={(e) => fact("risk_assessment", e.target.value)}
              maxLength={6000}
            />
          </label>
          <label>
            Proposed onboarding decision
            <select
              value={facts.proposed_decision}
              onChange={(e) => fact("proposed_decision", e.target.value)}
            >
              {["unresolved", "accept", "decline", "escalate"].map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <label>
            Private decision rationale
            <textarea
              value={facts.rationale}
              onChange={(e) => fact("rationale", e.target.value)}
              maxLength={6000}
            />
          </label>
          <Button
            disabled={!canRun || action.isPending}
            onClick={() =>
              perform(
                editing && current ? `${base}/${current.id}` : base,
                editing && current
                  ? { version: current.version, facts }
                  : {
                      reference,
                      title,
                      reviewer_id: reviewer,
                      facts,
                      idempotency_key: crypto.randomUUID(),
                    },
                editing ? "PATCH" : "POST",
              )
            }
          >
            {editing ? "Save revised private facts" : "Create restricted draft"}
          </Button>
        </fieldset>
      )}
      {current && (
        <>
          <p>
            Private case status: {current.status} · source state:{" "}
            {current.freshness} · version {current.version}
          </p>
          <BusinessEvidenceFacts data={current.facts} />
          <Button onClick={() => setShowHistory((v) => !v)}>
            Inspect private review history
          </Button>
          {showHistory && (
            <PrivateHistory path={`${base}/${current.id}/history`} />
          )}
          {current.can_prepare &&
            ["DRAFT", "REVISED"].includes(current.status) && (
              <>
                <Button
                  onClick={() => {
                    setFacts({ ...current.facts });
                    setEditing(true);
                  }}
                >
                  Revise private facts
                </Button>
                <label>
                  Private evidence attachment
                  <input
                    type="file"
                    onChange={(e) => setFile(e.target.files?.[0])}
                  />
                </label>
                <Button
                  disabled={!canUpload || !canRun || !file || action.isPending}
                  onClick={() => {
                    if (file) {
                      const form = new FormData();
                      form.append("file", file);
                      void perform(
                        `${base}/${current.id}/files?version=${current.version}`,
                        form,
                      );
                    }
                  }}
                >
                  Upload private evidence
                </Button>
              </>
            )}
          <ul>
            {current.files.map((f) => (
              <li key={f.id}>
                {f.filename} · version {f.number} · {f.scan_status}{" "}
                <Button
                  disabled={f.scan_status !== "CLEAN"}
                  onClick={async () => {
                    try {
                      const response = await apiResponse(
                        `${base}/${current.id}/files/${f.id}/download`,
                        {},
                        tenant,
                      );
                      const url = URL.createObjectURL(await response.blob());
                      const a = document.createElement("a");
                      a.href = url;
                      a.download = f.filename;
                      a.click();
                      setTimeout(() => URL.revokeObjectURL(url), 1000);
                    } catch (e) {
                      setError(
                        e instanceof Error
                          ? e
                          : new Error("Private download denied"),
                      );
                    }
                  }}
                >
                  Download clean private evidence
                </Button>
              </li>
            ))}
          </ul>
          <label>
            Private review comments
            <textarea
              value={comments}
              onChange={(e) => setComments(e.target.value)}
              maxLength={4000}
            />
          </label>
          {(current.can_prepare
            ? ["DRAFT", "REVISED"].includes(current.status)
              ? ["submit"]
              : []
            : current.can_decide
              ? current.status === "UNDER_REVIEW"
                ? ["approve", "return", "reject"]
                : ["APPROVED", "REJECTED"].includes(current.status)
                  ? ["reopen"]
                  : []
              : []
          ).map((a) => (
            <Button
              key={a}
              disabled={
                !canRun || comments.trim().length < 10 || action.isPending
              }
              onClick={() =>
                perform(`${base}/${current.id}/actions`, {
                  version: current.version,
                  action: a,
                  comments,
                })
              }
            >
              {a} private case
            </Button>
          ))}
        </>
      )}
      {error && <ErrorState error={error} />}
    </section>
  );
}

function PrivateHistory({ path }: { path: string }) {
  const history = useAPI<{ items: Record<string, unknown>[] }>(path);
  if (history.error) return <ErrorState error={history.error} />;
  return history.data ? (
    <BusinessEvidenceFacts data={{ revisions: history.data.items }} />
  ) : (
    <p>Loading private review history…</p>
  );
}
