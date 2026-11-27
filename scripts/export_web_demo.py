"""Export the synthetic demo cases as static JSON + HTML reports for a web preview.

Runs every case in demo_cases/cases_manifest.json through the normal review
workflow (offline: mock extraction, lexical retrieval) and writes:

    <out>/cases.json          all case data the web demo renders
    <out>/reports/<id>.html   the HTML review report the app would export

Usage:
    python scripts/export_web_demo.py --out <portfolio>/public/demos/legal-review
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.evaluation.demo_cases import (  # noqa: E402
    _offline_environment,
    ensure_case_files,
    list_cases,
    load_manifest,
    resolve_case_path,
)
from app.manual_review import default_manual_records  # noqa: E402
from app.parsers.excel_parser import parse_base_info, parse_evidence_index  # noqa: E402
from app.reports.html_report import build_html_report  # noqa: E402
from app.workflows.single_review import _parse_document, run_single_review_workflow  # noqa: E402


def _relative(value: str | None) -> str | None:
    """Turn absolute local paths (e.g. KB file paths) into repo-relative ones."""
    if not value:
        return value
    root = str(ROOT)
    for prefix in (root + "\\", root + "/"):
        if value.startswith(prefix):
            return value[len(prefix):].replace("\\", "/")
    return value


def _match_dict(match) -> dict:
    data = match.model_dump(mode="json")
    data["path"] = _relative(data.get("path"))
    return data


def export_case(case: dict, reports_dir: Path) -> dict:
    document_path = resolve_case_path(case["document_path"])
    base_info_path = resolve_case_path(case.get("base_info_path"))
    evidence_path = resolve_case_path(case.get("evidence_index_path"))

    workflow = run_single_review_workflow(
        document_path,
        base_info_path=base_info_path,
        evidence_index_path=evidence_path,
        document_profile=case.get("document_profile"),
        source_filename=document_path.name,
    )
    result = workflow.review_result
    if result is None:
        raise RuntimeError(f"{case['case_id']}: {workflow.errors}")

    chunks = _parse_document(document_path)
    base_info = parse_base_info(base_info_path) if base_info_path else []
    evidence = parse_evidence_index(evidence_path) if evidence_path else []

    findings = []
    for finding in result.findings:
        item = finding.model_dump(mode="json")
        item["reference_source"] = _relative(item.get("reference_source"))
        findings.append(item)

    knowledge = result.knowledge_context
    html = build_html_report(
        result.findings,
        result.external_fields,
        default_manual_records(case["case_id"], result.external_fields),
        mode_label=workflow.mode_label,
        document_profile=case.get("document_profile"),
        structured_extraction=result.structured_extraction,
        knowledge_context=knowledge,
    )
    for prefix in (str(ROOT) + "\\", str(ROOT) + "/"):
        html = html.replace(prefix, "")
    (reports_dir / f"{case['case_id']}.html").write_text(html, encoding="utf-8")

    extraction = result.structured_extraction
    return {
        "case_id": case["case_id"],
        "title": case.get("title", case["case_id"]),
        "description": case.get("description", ""),
        "document_profile": case.get("document_profile"),
        "file_name": document_path.name,
        "has_base_info": bool(base_info_path),
        "has_evidence_index": bool(evidence_path),
        "mode": workflow.mode,
        "mode_label": workflow.mode_label,
        "chunks": [chunk.model_dump(mode="json") for chunk in chunks],
        "base_info": [item.model_dump(mode="json") for item in base_info],
        "evidence_index": [item.model_dump(mode="json") for item in evidence],
        "findings": findings,
        "external_fields": [field.model_dump(mode="json") for field in result.external_fields],
        "extraction": {
            "mode": extraction.mode if extraction else None,
            "fallback_reason": extraction.fallback_reason if extraction else None,
            "prompt_version": extraction.prompt_version if extraction else None,
            "entities": [entity.model_dump(mode="json") for entity in extraction.entities] if extraction else [],
        },
        "knowledge": {
            "client_profile": _match_dict(knowledge.client_profile) if knowledge.client_profile else None,
            "templates": [_match_dict(match) for match in knowledge.templates],
            "clauses": [_match_dict(match) for match in knowledge.clauses],
            "statuses": [status.model_dump(mode="json") for status in knowledge.retrieval_statuses],
        },
        "report_path": f"reports/{case['case_id']}.html",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, type=Path, help="Output directory")
    args = parser.parse_args(argv)

    out_dir: Path = args.out
    reports_dir = out_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    manifest = load_manifest()
    cases = list_cases(manifest)
    ensure_case_files(cases)
    with _offline_environment():
        exported = [export_case(case, reports_dir) for case in cases]

    payload = {
        "schema_version": "web-demo-v1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_repo": "https://github.com/FredWen-S/Legal_Fact_Review_Demo",
        "cases": exported,
    }
    (out_dir / "cases.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    for case in exported:
        print(f"{case['case_id']}: {len(case['findings'])} findings, mode={case['mode']}")
    print(f"Wrote {out_dir / 'cases.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
