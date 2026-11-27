"""Build the 200-case matrix with incremental contracts and verified scope from the runtime UAE manifest and real receipts."""

import csv

import html

import json
import sys

from datetime import UTC, datetime

from pathlib import Path

from xml.etree import ElementTree



ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / "backend"))
from app.modules.jurisdictions.ae.advanced_specs import spec
PACKAGE = ROOT / "backend/app/modules/jurisdictions/ae"

DOCS = ROOT / "docs/mr-auditor-business"

DOCS.mkdir(parents=True, exist_ok=True)

manifest = json.loads((PACKAGE / "use_cases.json").read_text(encoding="utf-8"))

source_register = json.loads((PACKAGE / "source_register.json").read_text(encoding="utf-8"))

engine_definitions = [

    ("E01", "Jurisdiction, legal sources and effective rules", "jurisdictions; regulatory; approved tax/VAT/TP rule records"),

    ("E02", "Ingestion, OCR and extraction", "intelligence.documents; enterprise_ai.documents; clean evidence versions"),

    ("E03", "Ledger normalization and quality", "accounting; intelligence.foundations; approved mapping and source snapshots"),

    ("E04", "VAT", "vat.service; jurisdictions.ae.registration; jurisdictions.ae.vat_errors"),

    ("E05", "Corporate tax", "tax.service; tax.contracts; reviewed adjustment/loss/election records"),

    ("E06", "Free-zone CT", "tax.calculations.qfzp and approved activity/substance classifications"),

    ("E07", "Transfer pricing and relationships", "tp.service; supplied datasets; approved relationship/transaction records"),

    ("E08", "DMTT", "dmtt.service; separate group/entity inputs and scope decisions"),

    ("E09", "IFRS and disclosures", "ifrs.service; ifrs.contracts; ifrs.calculations; ifrs.fx"),

    ("E10", "Audit planning and sampling", "audit_execution; audit_analytics; approved materiality policies"),

    ("E11", "Journal analytics", "audit_analytics; explicit ML/rules/statistical execution modes"),

    ("E12", "Receivables and revenue", "ifrs ECL/revenue; country_workflows settlement/ECL procedures"),

    ("E13", "Payables and procurement", "country_workflows procurement, expenses and cutoff"),

    ("E14", "Cash, bank and treasury", "country_workflows bank-brs; reconciliation; ifrs.fx"),

    ("E15", "Assets, leases and impairment", "ifrs fixed-assets/lease/impairment engines"),

    ("E16", "Payroll and benefits", "country_workflows payroll/benefit sources; ifrs employee-benefits"),

    ("E17", "Inventory", "ifrs inventory/NRV; country_workflows count/movement bridge"),

    ("E18", "Group reporting", "ifrs consolidation/intercompany; tax groups remain separate"),

    ("E19", "Compliance readiness", "regulatory templates/checklists; tax-deadline records; supplied obligations"),

    ("E20", "Engagement, approval and evidence", "audit_execution; jurisdictions.ae.restricted_aml; lineage; immutable versions, private cases and source ACL inheritance"),

    ("E21", "Controlled AI orchestration", "enterprise_ai.business; reviewed recipes; separate optional language gateway"),

    ("E22", "External integration health", "connectors; stored scoped connection/sync status; controlled file import"),

]

engines = [{"id": key, "responsibility": title, "implementation": implementation,

            "state": "Partial", "meaning": "Existing bounded core plus connected adapters; not a standalone new microservice or blanket qualification"}

           for key, title, implementation in engine_definitions]

for engine in engines:
    engine["advanced_cases"] = [c["id"] for c in manifest["items"] if c["id"] >= 51 and engine["id"] in c["engines"]]
    engine["incremental_adapter"] = "ifrs.schedule_math; jurisdictions.ae.continuation; jurisdictions.ae.continuation_preview; jurisdictions.ae.advanced; enterprise_ai.business; advanced_lineage; audit_analytics.workbooks" if engine["advanced_cases"] else None
rows = []

for case in manifest["items"]:

    identifier = case["id"]

    tests = ["tests/unit/test_uae_business_cases.py::test_fifty_distinct_cases_have_bounded_approved_engine_graphs",

             "tests/qa_crud/test_uae_business_cases.py::test_all_fifty_case_entries_validate_real_scope_and_first_collection_step"]

    if identifier == 1:

        tests += ["tests/unit/test_uae_business_cases.py::test_registration_arithmetic_is_policy_driven_decimal_and_not_a_legal_determination"]

    if identifier == 7:

        tests += ["tests/unit/test_uae_property_facts.py"]

    if identifier == 8:

        tests += ["tests/unit/test_uae_vat_errors.py"]

    if identifier == 31:

        tests += ["tests/qa_crud/test_uae_business_cases.py::test_assistant_lease_action_matches_specialist_engine_and_rechecks_source",

                  "frontend/e2e/uae-business-cases.spec.ts"]

    if identifier == 45:

        tests += ["tests/unit/test_uae_business_cases.py::test_monetary_fx_is_not_realized_or_presentation_fx"]

    if identifier == 49:

        tests += ["tests/phase7/test_vat_workflows.py"]

    if identifier >= 51:

        tests = ["tests/unit/test_uae_advanced.py", "tests/qa_crud/test_uae_advanced.py::test_all_new_cases_have_real_approved_engine_actions_and_lineage"]

        if identifier==97:tests += ["tests/unit/test_workbook_integrity.py","tests/qa_crud/test_uae_advanced.py::test_original_xlsx_scanner_respects_quarantine_and_source_replacement"]

        if identifier in {52,91}:tests += ["frontend/e2e/uae-business-cases.spec.ts"]

    if identifier>=101:
        tests=["tests/unit/test_uae_continuation.py","tests/qa_crud/test_uae_continuation.py"]
        if identifier in {112,121}:tests.append("frontend/e2e/uae-business-cases.spec.ts")
    if identifier>=151:
        tests=["tests/unit/test_uae_assurance.py","tests/qa_crud/test_uae_assurance.py"]
        if identifier in {167,188}:tests.append("frontend/e2e/uae-business-cases.spec.ts")
    rows.append({**case,

                 "existing_capability": "; ".join(e["id"]+": "+e["implementation"] for e in engines if e["id"] in case["engines"]),

                 "incremental_work": (spec(identifier)["name"]+"; fields: "+", ".join(f["name"] for f in spec(identifier)["fields"])) if identifier>=51 else {46:"Unified GRC / CT / evidence-request calendar with source snapshots",48:"Restricted AML cases, private original files, independent review and immutable history"}.get(identifier,"Existing 01–50 connected adapter"),

                 "missing_work": case["limitations"], "ui": "/ai/uae-use-cases (authorized engagement/entity/period context)",

                 "api": ("GET/POST /ai/engagements/{eid}/restricted-aml; PATCH /{case}; POST /{case}/actions; POST /{case}/files?version=; GET /{case}/history; GET /{case}/files/{file}/download" if identifier==48 else f"GET /ai/engagements/{{eid}}/use-cases/{identifier}/inputs; POST /ai/command task={case['key']}; POST /ai/engagements/{{eid}}/use-cases/{identifier}/actions"),

                 "engine": ", ".join(case["engines"]),

                 "data_source": ", ".join(case["input_kinds"]) + "; current scoped snapshots/clean evidence and specialist runs as selected",

                 "approval": "Underlying specialist input approval; independent source/result review; consequential posting/sending/filing actions excluded",

                 "evidence": "Versioned source receipts, hashes, context/catalogue receipts, retained engine ID; generated papers inherit source permissions",

                 "tests": tests + (["tests/unit/test_uae_gap_closure.py", "tests/qa_crud/test_uae_gap_closure.py"] if identifier>=51 or identifier in {46,48} else []),
                 "shared_gap_controls": {"source_bindings": "approved-record field/value/version binding" if identifier>=51 else "existing native specialist source contract", "draft_preview": "51–200 eligible deterministic previews" if identifier>=51 else "existing specialist workflow", "cross_engagement_rule_scan": identifier==151, "unified_calendar": identifier==46, "off_market_initial_leaseback": identifier==168, "private_case_documents": identifier==48, "shared_code_freshness": "all 200 cases"},

                 "test_scope": ("Typed contract, calculation/checklist, approved-input HTTP execution for this case, idempotency and source-change propagation; independent numerical expectations cover selected computations. Browser coverage is cases 31, 52, 91, 112, 121, 167 and 188, not every sector/legal scenario." if identifier>=51 else "Original entries: scope/recipe/first read plus separately named specialist tests. Full specialist acceptance is not established."),

                 "new_capability_claim": "Connected business adapter/control improvement; existing numeric engines are reused, not counted as new engines"})



verification = {"generated_at": datetime.now(UTC).isoformat(), "runs": [], "overlap_warning": "Test runs overlap; counts must not be added as unique coverage"}

for path in sorted((DOCS / "evidence").glob("*.xml")):

    root = ElementTree.parse(path).getroot()

    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")

    verification["runs"].append({"file": path.name, **{key: sum(int(s.attrib.get(key, 0)) for s in suites) for key in ("tests", "failures", "errors", "skipped")}})

browser = DOCS / "evidence/browser-results.json"

if browser.exists():

    verification["browser"] = json.loads(browser.read_text(encoding="utf-8"))["stats"]

(DOCS / "capability-matrix.json").write_text(json.dumps({"scope": "200 business cases: preserved 01–150 plus incremental 151–200", "release_status": "Partial specialist coverage; all cases have explicit limits", "items": rows}, indent=2))

(DOCS / "engine-connection-map.json").write_text(json.dumps({"engines": engines}, indent=2))

(DOCS / "legal-source-register.json").write_text(json.dumps(source_register, indent=2))

(DOCS / "verification.json").write_text(json.dumps(verification, indent=2))

columns = ["id", "title", "scope_status", "completion_status", "existing_capability", "incremental_work", "missing_work", "ui", "api", "engine", "data_source", "approval", "evidence", "test_scope", "limitations"]

with (DOCS / "capability-matrix.csv").open("w", newline="", encoding="utf-8-sig") as stream:

    writer = csv.DictWriter(stream, fieldnames=columns)

    writer.writeheader()

    for row in rows:

        writer.writerow({key: "; ".join(row[key]) if isinstance(row[key], list) else row[key] for key in columns})

headings = ["Case", "Status", "UI / API", "Engine", "Sources / approval / evidence", "Verification", "Limits / blockers"]

cells = [[f"{r['id']:02}. {r['title']}",r["completion_status"],r["ui"]+"; "+r["api"],r["engine"],r["data_source"]+"; "+r["approval"]+"; "+r["evidence"],r["test_scope"],"; ".join(r["limitations"])] for r in rows]

body = ''.join('<tr>' + ''.join('<td>' + html.escape(str(value)) + '</td>' for value in row) + '</tr>' for row in cells)

(DOCS / "capability-matrix.html").write_text('<!doctype html><html lang="en"><meta charset="utf-8"><title>Mr Auditor UAE business capability matrix</title><style>body{font:14px system-ui;margin:24px;color:#17212b}h1{font-size:24px}table{border-collapse:collapse;width:100%}td,th{padding:10px;border:1px solid #d7dce2;vertical-align:top;text-align:left}th{background:#edf2f6;position:sticky;top:0}</style><h1>Mr Auditor · 200 UAE business workstreams</h1><p>Connected bounded implementations and existing-engine improvements. Schedules and engine adapters do not establish full financial/legal acceptance.</p><p>Case 49 remains blocked for its full requested scope; every case retains explicit limitations. Cases 51–200 have real approved-schedule HTTP execution checks. Full legal/sector acceptance is not established.</p><table><thead><tr>'+''.join('<th>'+html.escape(h)+'</th>' for h in headings)+'</tr></thead><tbody>'+body+'</tbody></table></html>', encoding='utf-8')

canvas = '''import {H1,H2,Text,Table,Stack,TextInput,useState} from 'cursor/canvas';

const rows=__ROWS__;

const engines=__ENGINES__;

export default function UAECaseMatrix(){const [query,setQuery]=useState('');const visible=rows.filter(r=>r.join(' ').toLowerCase().includes(query.toLowerCase()));return <Stack style={{padding:24,gap:16}}>

<H1>Mr Auditor: UAE business workstreams</H1><Text>200 connected case entries; existing calculation engines are reused. Full specialist acceptance is not established for all cases. Case 49 remains blocked for its full requested scope.</Text>

<Text tone="secondary" size="small">Source: current repository manifest and actual synthetic HTTP/browser receipts. Entry-path verification does not establish legal correctness or production readiness.</Text>

<TextInput value={query} onChange={setQuery} placeholder="Filter by case, engine or blocker" />

<Text tone="secondary" size="small">{visible.length} matching cases</Text>{visible.length>0&&<Table headers={__HEADINGS__} rows={visible} stickyHeader />}

<H2>Connected engine responsibilities</H2><Table headers={['Engine','Responsibility','Repository services','Scope']} rows={engines} />

<H2>Evidence and outstanding controls</H2><Text>Actual browser verification covers synthetic record ingestion, assistant collection, shared lease calculation, source inspection and an unposted workpaper. Permission inheritance prevents a general paper reader from gaining access to IFRS evidence. Current e-invoicing readiness requires operative-source adoption and provider qualification. Restricted AML case/document storage is implemented; external notification delivery remains unavailable.</Text>

</Stack>}

'''.replace('__ROWS__', json.dumps(cells)).replace('__HEADINGS__',json.dumps(headings)).replace('__ENGINES__',json.dumps([[e['id'],e['responsibility'],e['implementation'],e['state']] for e in engines]))

target = Path.home() / ".cursor/projects/c-Indian-Servers-TheAuditor/canvases/mr-auditor-uae-business-cases.canvas.tsx"

target.write_text(canvas, encoding="utf-8")

print(json.dumps({"cases": len(rows), "engines": len(engines), "blocked_full_scope": [r['id'] for r in rows if r['completion_status']=='Blocked'], "canvas": str(target)}))


from app.modules.jurisdictions.ae.advanced import Schedule, ROW_MODELS
(DOCS / "engine-contracts-101-150.json").write_text(json.dumps({"version":"uae-business-contracts/3","transport":"Financial decimal strings; no binary floating-point inputs","schedule_schema":Schedule.model_json_schema(),"items":[{"id":i,"row_schema":ROW_MODELS[i].model_json_schema(),"approved_input_action":"advanced-review","draft_preview_mode":"deterministic_draft_preview; never approved","limitations":spec(i)["limitation"]} for i in range(101,151)]},indent=2),encoding="utf-8")

(DOCS / "engine-contracts-151-200.json").write_text(json.dumps({"version":"uae-business-contracts/4","execution_modes":["trained_model","statistical_baseline","rules_baseline","diagnostic_mock","unavailable"],"schedule_schema":Schedule.model_json_schema(),"items":[{"id":i,"row_schema":ROW_MODELS[i].model_json_schema(),"approved_input_action":"advanced-review","limitations":spec(i)["limitation"]} for i in range(151,201)]},indent=2),encoding="utf-8")

from app.modules.jurisdictions.ae.source_bindings import SourceBinding
from app.modules.jurisdictions.ae.restricted_aml import AMLInput, AMLUpdate, AMLAction
from app.modules.jurisdictions.ae.use_cases import implementation_sha256
(DOCS / "shared-engine-contracts-v5.json").write_text(json.dumps({"version":"uae-shared-controls/5","database_migration":"0022","shared_implementation_sha256":implementation_sha256(),"source_binding_schema":SourceBinding.model_json_schema(),"private_aml_input":AMLInput.model_json_schema(),"private_aml_update":AMLUpdate.model_json_schema(),"private_aml_action":AMLAction.model_json_schema(),"source_binding_cases":list(range(51,201)),"case_controls":[{"id":c["id"],"status":c["completion_status"],"controls":c["shared_gap_controls"],"remaining":c["limitations"]} for c in rows]},indent=2),encoding="utf-8")
