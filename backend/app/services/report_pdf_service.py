"""Presentation-layer PDF export for validated investigation reports."""

from __future__ import annotations

import html
import re
import unicodedata
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Iterable
from uuid import UUID

import reportlab
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    LongTable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.schemas.findings import AgentObservation
from app.schemas.investigation_report import (
    InvestigationReport,
    ReportEvidenceStatement,
)
from app.schemas.rca import RCAHypothesis

_INK = colors.HexColor("#18324A")
_MUTED = colors.HexColor("#526579")
_ACCENT = colors.HexColor("#167D83")
_RULE = colors.HexColor("#D7E0E8")
_PALE = colors.HexColor("#F2F6F8")
_SOURCE_LABELS = {
    "historical_rag": "Historical RAG",
    "application_logs": "Logs",
    "service_metrics": "Metrics",
    "prometheus": "Prometheus",
    "grafana": "Grafana",
}
_STATUS_LABELS = {
    "completed": "Completed",
    "partial": "Partial investigation",
    "insufficient_evidence": "Insufficient evidence",
    "failed": "Failed",
}
_DECISION_LABELS = {
    "ready_for_rca": "Ready for root-cause analysis",
    "needs_more_evidence": "Needs more evidence",
    "conflicting_evidence": "Conflicting evidence",
    "no_evidence": "No evidence available",
}
_FONT_NAMES: tuple[str, str, str] | None = None


def _font_names() -> tuple[str, str, str]:
    global _FONT_NAMES
    if _FONT_NAMES is not None:
        return _FONT_NAMES

    font_dir = Path(reportlab.__file__).parent / "fonts"
    regular_path = font_dir / "Vera.ttf"
    bold_path = font_dir / "VeraBd.ttf"
    italic_path = font_dir / "VeraIt.ttf"
    if regular_path.exists() and bold_path.exists():
        regular, bold, italic = "IncidentVera", "IncidentVera-Bold", "IncidentVera-Italic"
        registered = set(pdfmetrics.getRegisteredFontNames())
        if regular not in registered:
            pdfmetrics.registerFont(TTFont(regular, str(regular_path)))
            pdfmetrics.registerFont(TTFont(bold, str(bold_path)))
            if italic_path.exists():
                pdfmetrics.registerFont(TTFont(italic, str(italic_path)))
            else:
                italic = regular
            pdfmetrics.registerFontFamily(
                regular,
                normal=regular,
                bold=bold,
                italic=italic,
                boldItalic=bold,
            )
        _FONT_NAMES = regular, bold, italic
    else:
        _FONT_NAMES = "Helvetica", "Helvetica-Bold", "Helvetica-Oblique"
    return _FONT_NAMES


def _escape(value: object) -> str:
    if value is None:
        return ""
    return html.escape(str(value), quote=True).replace("\r\n", "\n").replace(
        "\n", "<br/>"
    )


def _paragraph(value: object, style: ParagraphStyle) -> Paragraph:
    return Paragraph(_escape(value), style)


def _format_time(value: datetime | None) -> str:
    if value is None:
        return "Not provided"
    return value.isoformat(sep=" ", timespec="seconds")


def _source_name(source_type: str) -> str:
    return _SOURCE_LABELS.get(source_type, source_type.replace("_", " ").title())


def _status_label(report: InvestigationReport) -> str:
    return _STATUS_LABELS.get(report.report_status, report.report_status.replace("_", " ").title())


def report_pdf_filename(report: InvestigationReport) -> str:
    title = (
        report.executive_summary.title
        if report.executive_summary
        else report.incident_overview.title
        if report.incident_overview
        else report.title
        or report.affected_service
        or "investigation"
    )
    normalized = unicodedata.normalize("NFKD", title)
    slug = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "_", slug).strip("_")[:64] or "investigation"
    return f"incident_report_{slug}_{report.generated_at:%Y%m%d}.pdf"


def _styles() -> dict[str, ParagraphStyle]:
    regular, bold, italic = _font_names()
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "IncidentTitle",
            parent=base["Title"],
            fontName=bold,
            fontSize=23,
            leading=28,
            textColor=_INK,
            alignment=TA_CENTER,
            spaceAfter=8,
        ),
        "subtitle": ParagraphStyle(
            "IncidentSubtitle",
            parent=base["Normal"],
            fontName=regular,
            fontSize=10,
            leading=14,
            textColor=_MUTED,
            alignment=TA_CENTER,
            spaceAfter=14,
        ),
        "section": ParagraphStyle(
            "IncidentSection",
            parent=base["Heading2"],
            fontName=bold,
            fontSize=14,
            leading=18,
            textColor=_INK,
            spaceBefore=10,
            spaceAfter=7,
            keepWithNext=True,
        ),
        "subsection": ParagraphStyle(
            "IncidentSubsection",
            parent=base["Heading3"],
            fontName=bold,
            fontSize=10.5,
            leading=14,
            textColor=_ACCENT,
            spaceBefore=6,
            spaceAfter=4,
            keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "IncidentBody",
            parent=base["BodyText"],
            fontName=regular,
            fontSize=9.2,
            leading=13.2,
            textColor=_INK,
            spaceAfter=6,
            splitLongWords=True,
        ),
        "small": ParagraphStyle(
            "IncidentSmall",
            parent=base["BodyText"],
            fontName=regular,
            fontSize=7.6,
            leading=10,
            textColor=_MUTED,
            splitLongWords=True,
        ),
        "table_header": ParagraphStyle(
            "IncidentTableHeader",
            parent=base["BodyText"],
            fontName=bold,
            fontSize=8,
            leading=10,
            textColor=colors.white,
        ),
        "table_body": ParagraphStyle(
            "IncidentTableBody",
            parent=base["BodyText"],
            fontName=regular,
            fontSize=7.5,
            leading=10,
            textColor=_INK,
            splitLongWords=True,
        ),
        "meta_label": ParagraphStyle(
            "IncidentMetaLabel",
            parent=base["BodyText"],
            fontName=bold,
            fontSize=8,
            leading=10,
            textColor=_MUTED,
        ),
        "meta_value": ParagraphStyle(
            "IncidentMetaValue",
            parent=base["BodyText"],
            fontName=regular,
            fontSize=8.5,
            leading=11,
            textColor=_INK,
            splitLongWords=True,
        ),
        "status": ParagraphStyle(
            "IncidentStatus",
            parent=base["BodyText"],
            fontName=bold,
            fontSize=10,
            leading=14,
            textColor=_ACCENT,
        ),
        "italic": ParagraphStyle(
            "IncidentItalic",
            parent=base["BodyText"],
            fontName=italic,
            fontSize=9,
            leading=13,
            textColor=_MUTED,
            spaceAfter=6,
        ),
    }


def _page_decoration(canvas, document) -> None:
    canvas.saveState()
    page_width, page_height = A4
    canvas.setStrokeColor(_RULE)
    canvas.setLineWidth(0.5)
    canvas.line(document.leftMargin, page_height - 34, page_width - document.rightMargin, page_height - 34)
    canvas.setFont(_font_names()[0], 7)
    canvas.setFillColor(_MUTED)
    if document.page > 1:
        canvas.drawString(document.leftMargin, page_height - 27, "Incident Investigation Report")
    canvas.line(document.leftMargin, 30, page_width - document.rightMargin, 30)
    canvas.drawString(
        document.leftMargin,
        18,
        "Generated by Agentic RAG IT Incident Investigator",
    )
    canvas.drawRightString(page_width - document.rightMargin, 18, f"Page {document.page}")
    canvas.restoreState()


def _bullet_items(items: Iterable[str], styles: dict[str, ParagraphStyle]) -> list[Paragraph]:
    return [
        _paragraph(f"- {item}", styles["body"])
        for item in items
        if isinstance(item, str) and item.strip()
    ]


def _evidence_map(report: InvestigationReport) -> dict[str, object]:
    return {item.evidence_id: item for item in report.evidence_references}


def _statement(
    label: str,
    statement: ReportEvidenceStatement | AgentObservation,
    evidence_by_id: dict[str, object],
    styles: dict[str, ParagraphStyle],
) -> list[object]:
    if isinstance(statement, ReportEvidenceStatement):
        text = statement.statement
        evidence_ids = statement.evidence_ids
    else:
        text = statement.observation
        evidence_ids = statement.evidence_ids
    sources = sorted(
        {
            _source_name(evidence_by_id[item].source_type)
            for item in evidence_ids
            if item in evidence_by_id
        }
    )
    trace = []
    if evidence_ids:
        trace.append("Evidence: " + ", ".join(evidence_ids))
    if sources:
        trace.append("Source: " + ", ".join(sources))
    return [
        Paragraph(f"<b>{_escape(label)}:</b> {_escape(text)}", styles["body"]),
        _paragraph(" · ".join(trace), styles["small"]) if trace else Spacer(1, 2),
    ]


def _append_hypothesis_details(
    story: list[object],
    hypothesis: RCAHypothesis,
    styles: dict[str, ParagraphStyle],
) -> None:
    if hypothesis.diagnostic_rationale:
        story.append(Paragraph(
            f"<b>Rationale:</b> {_escape(hypothesis.diagnostic_rationale)}",
            styles["body"],
        ))
    if hypothesis.missing_evidence:
        story.append(Paragraph("<b>Missing evidence:</b>", styles["body"]))
        story.extend(_bullet_items(hypothesis.missing_evidence, styles))
    if hypothesis.diagnostic_steps:
        story.append(Paragraph("<b>Troubleshooting steps:</b>", styles["body"]))
        story.extend(_bullet_items(hypothesis.diagnostic_steps, styles))
    if hypothesis.diagnostic_commands:
        story.append(Paragraph(
            "<b>Grounded commands / queries:</b>",
            styles["body"],
        ))
        story.extend(_bullet_items(hypothesis.diagnostic_commands, styles))
    if hypothesis.conditional_solution:
        story.append(Paragraph(
            f"<b>Conditional solution:</b> {_escape(hypothesis.conditional_solution)}",
            styles["body"],
        ))
    if hypothesis.risk:
        story.append(Paragraph(
            f"<b>Risk:</b> {_escape(hypothesis.risk)}",
            styles["body"],
        ))
    if hypothesis.verification_steps:
        story.append(Paragraph("<b>Verification:</b>", styles["body"]))
        story.extend(_bullet_items(hypothesis.verification_steps, styles))


def _evidence_rows(report: InvestigationReport) -> list[object]:
    styles = _styles()
    refs = report.evidence_references
    if not refs:
        return [_paragraph("No evidence references were included in the saved report.", styles["italic"])]

    relevant_ids: set[str] = set()
    if report.executive_summary:
        relevant_ids.update(report.executive_summary.supporting_evidence_ids)
    if report.evidence_analysis:
        for statement in (
            *report.evidence_analysis.confirmed_facts,
            *report.evidence_analysis.hypotheses,
            *report.evidence_analysis.contradictory_evidence,
        ):
            relevant_ids.update(statement.evidence_ids)
        for group in report.evidence_analysis.groups:
            for observation in group.observations:
                relevant_ids.update(observation.evidence_ids)
    if report.root_cause_analysis and report.root_cause_analysis.primary_finding:
        finding = report.root_cause_analysis.primary_finding
        relevant_ids.update(finding.supporting_evidence_ids)
        relevant_ids.update(finding.contradicting_evidence_ids)
    if report.root_cause:
        relevant_ids.update(report.root_cause.supporting_evidence_ids)
        relevant_ids.update(report.root_cause.contradicting_evidence_ids)
    for recommendation in report.recommendations:
        relevant_ids.update(recommendation.supporting_evidence_ids)
    if report.supervisor_decision:
        relevant_ids.update(report.supervisor_decision.supporting_evidence_ids)

    selected = [ref for ref in refs if ref.evidence_id in relevant_ids]
    if not selected:
        selected = refs
    cap = 12
    visible = selected[:cap]
    rows = [[
        _paragraph("Evidence", styles["table_header"]),
        _paragraph("Source", styles["table_header"]),
        _paragraph("Time window", styles["table_header"]),
        _paragraph("Observation", styles["table_header"]),
        _paragraph("Relevance", styles["table_header"]),
        _paragraph("Limitation", styles["table_header"]),
    ]]
    for ref in visible:
        relation_ids = [
            *ref.associated_finding_ids,
            *ref.associated_recommendation_ids,
        ]
        relevance = (
            "Related to " + ", ".join(relation_ids)
            if relation_ids
            else "Context only; no causal link is implied."
        )
        time_window = (
            _format_time(ref.observed_at)
            if ref.observed_at
            else (
                f"{_format_time(ref.time_range_start)} to "
                f"{_format_time(ref.time_range_end)}"
                if ref.time_range_start or ref.time_range_end
                else "Not supplied"
            )
        )
        limitation = (
            "Historical context only; cannot establish current behavior."
            if ref.source_classification == "historical"
            else (
                "No time anchor; temporal alignment cannot be assessed. "
                "This observation alone does not establish causation."
                if not any((ref.observed_at, ref.time_range_start, ref.time_range_end))
                else "An observation alone does not establish causation."
            )
        )
        rows.append([
            _paragraph(ref.evidence_id, styles["table_body"]),
            _paragraph(
                f"{_source_name(ref.source_type)} ({ref.source_classification})",
                styles["table_body"],
            ),
            _paragraph(time_window, styles["table_body"]),
            _paragraph(ref.description, styles["table_body"]),
            _paragraph(relevance, styles["table_body"]),
            _paragraph(limitation, styles["table_body"]),
        ])
    table = LongTable(
        rows,
        colWidths=[0.78 * inch, 0.9 * inch, 1.05 * inch, 1.95 * inch, 1.0 * inch, 1.12 * inch],
        repeatRows=1,
        hAlign="LEFT",
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), _INK),
        ("GRID", (0, 0), (-1, -1), 0.35, _RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, _PALE]),
    ]))
    elements: list[object] = [table]
    if len(refs) > len(visible):
        elements.append(Spacer(1, 5))
        elements.append(_paragraph(
            f"{len(refs) - len(visible)} additional evidence references are omitted from this summary. "
            "The complete evidence remains available in the investigation history.",
            styles["small"],
        ))
    return elements


def _build_story(
    report: InvestigationReport,
    investigation_id: UUID | str,
    incident_title: str | None,
    incident_description: str | None,
    service_name: str | None,
    severity: str | None,
    investigation_started_at: datetime | None,
) -> list[object]:
    styles = _styles()
    story: list[object] = []
    overview = report.incident_overview
    summary = report.executive_summary
    title = (
        summary.title
        if summary
        else overview.title
        if overview
        else report.title
        or incident_title
        or "Incident Investigation"
    )
    service = (
        service_name
        or (", ".join(overview.affected_services) if overview and overview.affected_services else None)
        or (", ".join(summary.affected_services) if summary and summary.affected_services else None)
        or report.affected_service
        or "Not provided"
    )
    severity_value = (
        severity
        or (summary.severity if summary else None)
        or (overview.severity if overview else None)
        or "Not provided"
    )

    story.append(Paragraph("Agentic RAG IT Incident Investigator", styles["subtitle"]))
    story.append(Paragraph("Incident Investigation Report", styles["title"]))
    story.append(_paragraph(title, styles["subtitle"]))

    metadata_rows = [
        [_paragraph("Investigation ID", styles["meta_label"]), _paragraph(investigation_id, styles["meta_value"])],
        [_paragraph("Affected service", styles["meta_label"]), _paragraph(service, styles["meta_value"])],
        [_paragraph("Severity", styles["meta_label"]), _paragraph(severity_value, styles["meta_value"])],
        [_paragraph("Investigation status", styles["meta_label"]), _paragraph(_status_label(report), styles["status"])],
        [_paragraph("Incident time", styles["meta_label"]), _paragraph(_format_time(overview.start_time if overview else None), styles["meta_value"])],
        [_paragraph("Investigation started", styles["meta_label"]), _paragraph(_format_time(investigation_started_at), styles["meta_value"])],
        [_paragraph("Report generated", styles["meta_label"]), _paragraph(_format_time(report.generated_at), styles["meta_value"])],
    ]
    metadata = Table(metadata_rows, colWidths=[1.45 * inch, 5.35 * inch], hAlign="LEFT")
    metadata.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), _PALE),
        ("BOX", (0, 0), (-1, -1), 0.5, _RULE),
        ("INNERGRID", (0, 0), (-1, -1), 0.3, _RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.extend([metadata, Spacer(1, 13)])

    story.append(Paragraph("Incident Overview", styles["section"]))
    story.append(Paragraph("Executive Summary", styles["section"]))
    story.append(_paragraph(
        summary.investigation_outcome if summary else report.incident_summary,
        styles["body"],
    ))
    if summary and summary.business_impact:
        story.append(Paragraph(
            f"<b>Business impact reported:</b> {_escape(summary.business_impact)}",
            styles["body"],
        ))
    else:
        story.append(Paragraph(
            "<b>Impact assessment:</b> Business and production impact were not "
            "established from the available evidence.",
            styles["body"],
        ))
    decision = report.supervisor_decision
    if decision:
        decision_label = _DECISION_LABELS.get(
            decision.decision_status,
            decision.decision_status.replace("_", " ").title(),
        )
        story.append(Paragraph(
            f"<b>Supervisor decision:</b> {_escape(decision_label)}. "
            f"{_escape(decision.decision_rationale)}",
            styles["body"],
        ))

    story.append(PageBreak())
    story.append(Paragraph("Problem Investigated", styles["section"]))
    original_description = incident_description or (
        overview.description if overview else None
    )
    if original_description:
        story.append(Paragraph(
            f"<b>Reported incident:</b> {_escape(original_description)}",
            styles["body"],
        ))
    else:
        story.append(_paragraph("The saved report did not include an incident description.", styles["body"]))
    story.append(Paragraph(f"<b>Service:</b> {_escape(service)}", styles["body"]))
    if overview and overview.reported_symptoms:
        story.append(Paragraph("Reported symptoms", styles["subsection"]))
        story.extend(_bullet_items(overview.reported_symptoms, styles))
    if overview and overview.investigation_scope:
        story.append(Paragraph("Investigation scope", styles["subsection"]))
        story.append(_paragraph(overview.investigation_scope, styles["body"]))
    elif report.investigation_metadata:
        story.append(_paragraph(
            f"Investigation status: {report.investigation_metadata.investigation_status}",
            styles["body"],
        ))

    story.append(Paragraph("Evidence & Findings", styles["section"]))
    evidence_by_id = _evidence_map(report)
    analysis = report.evidence_analysis
    if analysis and analysis.confirmed_facts:
        story.append(Paragraph("Confirmed observations", styles["subsection"]))
        for item in analysis.confirmed_facts:
            story.extend(_statement("Confirmed observation", item, evidence_by_id, styles))
    if analysis and analysis.hypotheses:
        story.append(Paragraph("Possible explanations", styles["subsection"]))
        for item in analysis.hypotheses:
            story.extend(_statement("Possible explanation", item, evidence_by_id, styles))
    if analysis and analysis.contradictory_evidence:
        story.append(Paragraph("Conflicting observations", styles["subsection"]))
        for item in analysis.contradictory_evidence:
            story.extend(_statement("Conflicting observation", item, evidence_by_id, styles))
    observations = report.observations or report.current_findings or report.historical_findings
    if not observations and analysis:
        observations = [
            observation
            for group in analysis.groups
            for observation in group.observations
        ]
    if not (analysis and (analysis.confirmed_facts or analysis.hypotheses or analysis.contradictory_evidence)):
        if observations:
            for item in observations:
                label = (
                    "Confirmed observation"
                    if item.evidence_classification == "current"
                    else "Historical context"
                )
                story.extend(_statement(label, item, evidence_by_id, styles))
        else:
            story.append(_paragraph("No findings were established in the saved report.", styles["italic"]))

    story.append(Paragraph("Root Cause Analysis", styles["section"]))
    rca = report.root_cause_analysis
    supervisor_ready = decision is None or decision.decision_status != "no_evidence"
    if decision and decision.decision_status != "ready_for_rca":
        decision_label = _DECISION_LABELS.get(
            decision.decision_status,
            decision.decision_status.replace("_", " ").title(),
        )
        story.append(Paragraph(
            f"<b>Supervisor assessment: {_escape(decision_label)}.</b> "
            + _escape(decision.evidence_summary),
            styles["body"],
        ))
    if (
        rca
        and rca.status == "completed"
        and rca.primary_finding
        and supervisor_ready
        and report.report_status != "insufficient_evidence"
    ):
        finding = rca.primary_finding
        cause_label = (
            "Confirmed root cause"
            if rca.root_cause_status == "confirmed"
            else "Probable cause (unconfirmed)"
        )
        story.append(Paragraph(f"<b>{cause_label}:</b> {_escape(finding.root_cause)}", styles["body"]))
        story.append(_paragraph(finding.causal_reasoning, styles["body"]))
        story.append(_paragraph(
            f"Confidence: {finding.confidence:.0%}. {finding.confidence_explanation}",
            styles["body"],
        ))
        if finding.supporting_evidence_ids:
            story.append(_paragraph("Supporting evidence: " + ", ".join(finding.supporting_evidence_ids), styles["small"]))
    elif report.root_cause and supervisor_ready and report.report_status != "insufficient_evidence":
        story.append(Paragraph(f"<b>Probable cause:</b> {_escape(report.root_cause.probable_cause)}", styles["body"]))
        story.append(_paragraph(report.root_cause.explanation, styles["body"]))
        story.append(_paragraph(
            f"Confidence: {report.root_cause.confidence:.0%}",
            styles["body"],
        ))
    else:
        story.append(_paragraph(
            "Root cause could not be confirmed from the available evidence.",
            styles["body"],
        ))
    all_hypotheses = [*rca.alternative_hypotheses, *rca.hypotheses] if rca else []
    evidence_hypotheses = sorted(
            (item for item in all_hypotheses if item.basis == "evidence"),
            key=lambda item: (
                -(item.confidence if item.confidence is not None else -1),
                item.hypothesis_id,
            ),
    )
    context_hypotheses = [
        item
        for item in all_hypotheses
        if item.basis == "service_symptom_context"
    ]
    if rca:
        if evidence_hypotheses:
            story.append(Paragraph(
                "Ranked Probable Causes",
                styles["subsection"],
            ))
            story.append(Paragraph(
                "Ranked evidence-based hypotheses (unconfirmed)",
                styles["subsection"],
            ))
            for index, item in enumerate(evidence_hypotheses, start=1):
                story.append(_paragraph(
                    f"{index}. {_escape(item.description)} "
                    f"(status: {_escape(item.status)}; qualitative confidence: "
                    f"{item.confidence:.0%}; evidence: "
                    f"{_escape(', '.join(item.supporting_evidence_ids + item.contradicting_evidence_ids))})",
                    styles["body"],
                ))
        if context_hypotheses:
            story.append(Paragraph(
                "Generic diagnostic possibilities (prioritized for triage only; ordering is not likelihood; no evidence or confidence assigned)",
                styles["subsection"],
            ))
            context_hypotheses.sort(
                key=lambda item: (
                    item.diagnostic_priority
                    if item.diagnostic_priority is not None
                    else 2**31,
                    item.hypothesis_id,
                )
            )
            for index, item in enumerate(context_hypotheses, start=1):
                story.append(_paragraph(
                    f"Diagnostic priority {item.diagnostic_priority or index}: "
                    f"{_escape(item.description)}",
                    styles["body"],
                ))
    story.append(Paragraph("Investigation Gaps", styles["section"]))
    all_gaps = list(dict.fromkeys(
        [
            *(item.description for item in (rca.evidence_gaps if rca else [])),
            *(item.description for item in report.evidence_gaps),
        ]
    ))
    if all_gaps:
        story.extend(_bullet_items(all_gaps, styles))
    elif report.report_status in {"partial", "insufficient_evidence"}:
        story.append(_paragraph(
            "Current evidence did not establish the root cause; obtain the specific "
            "time-aligned observations described in the diagnostic plan.",
            styles["body"],
        ))
    if report.investigation_metadata:
        agent_gaps = [
            *report.investigation_metadata.errors,
            *report.investigation_metadata.warnings,
        ]
        if agent_gaps:
            story.append(Paragraph("Agent and source limitations", styles["subsection"]))
            story.extend(_bullet_items(agent_gaps, styles))

    story.append(Paragraph("Investigation Timeline", styles["section"]))
    timeline = list(report.timeline)
    if timeline:
        def timeline_key(event):
            if event.timestamp is None:
                return (1, "")
            timestamp = (
                event.timestamp.astimezone(timezone.utc).isoformat()
                if event.timestamp.tzinfo
                else event.timestamp.isoformat()
            )
            return (0, timestamp)

        timeline.sort(key=timeline_key)
        timeline_rows = [[
            _paragraph("Timestamp", styles["table_header"]),
            _paragraph("Event or observation", styles["table_header"]),
            _paragraph("Source", styles["table_header"]),
        ]]
        for event in timeline:
            timeline_rows.append([
                _paragraph(_format_time(event.timestamp), styles["table_body"]),
                _paragraph(event.description, styles["table_body"]),
                _paragraph(_source_name(event.source), styles["table_body"]),
            ])
        timeline_table = LongTable(
            timeline_rows,
            colWidths=[1.35 * inch, 4.0 * inch, 1.45 * inch],
            repeatRows=1,
            hAlign="LEFT",
        )
        timeline_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), _INK),
            ("GRID", (0, 0), (-1, -1), 0.35, _RULE),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, _PALE]),
        ]))
        story.append(timeline_table)
    else:
        story.append(_paragraph(
            "An investigation timeline could not be reliably reconstructed from the available data.",
            styles["italic"],
        ))

    story.append(Paragraph("Recommendations", styles["section"]))
    if report.recommendations:
        priority_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        recommendations = sorted(
            report.recommendations,
            key=lambda item: priority_order.get(item.priority, 4),
        )
        for recommendation in recommendations:
            story.append(Paragraph(
                f"{_escape(recommendation.title or recommendation.action or 'Recommendation')} "
                f"<font size='8' color='#526579'>"
                f"({ _escape(recommendation.priority_code or '') } · "
                f"{ _escape(recommendation.priority.title()) } priority)</font>",
                styles["subsection"],
            ))
            for label, value in (
                ("Action", recommendation.description or recommendation.action),
                ("Why", recommendation.rationale),
                ("Expected result", recommendation.expected_impact or recommendation.expected_outcome),
            ):
                if value:
                    story.append(Paragraph(f"<b>{label}:</b> {_escape(value)}", styles["body"]))
            if recommendation.verification_steps:
                story.append(Paragraph("<b>Verification:</b>", styles["body"]))
                story.extend(_bullet_items(recommendation.verification_steps, styles))
            if recommendation.prerequisites:
                story.append(Paragraph("<b>Prerequisites:</b>", styles["body"]))
                story.extend(_bullet_items(recommendation.prerequisites, styles))
            if recommendation.implementation_effort:
                story.append(Paragraph(
                    f"<b>Estimated effort:</b> {_escape(recommendation.implementation_effort)}",
                    styles["body"],
                ))
            if recommendation.rollback_considerations:
                story.append(Paragraph("<b>Conditional / rollback notes:</b>", styles["body"]))
                story.extend(_bullet_items(recommendation.rollback_considerations, styles))
            if recommendation.supporting_evidence_ids:
                story.append(_paragraph(
                    "Supporting current evidence: "
                    + ", ".join(recommendation.supporting_evidence_ids),
                    styles["small"],
                ))
            if recommendation.implementation_risk or recommendation.risk_or_caution or recommendation.requires_human_approval:
                risk = recommendation.implementation_risk or recommendation.risk_or_caution
                if recommendation.requires_human_approval:
                    risk = (risk + " " if risk else "") + "Human approval is required."
                story.append(Paragraph(f"<b>Risk / approval:</b> {_escape(risk)}", styles["body"]))
    else:
        story.append(_paragraph(
            "No recommendations were included in the saved report.",
            styles["italic"],
        ))

    story.append(Paragraph("Step-by-Step Troubleshooting & Solutions", styles["section"]))
    if all_hypotheses:
        for item in [*evidence_hypotheses, *context_hypotheses]:
            story.append(Paragraph(_escape(item.description), styles["subsection"]))
            _append_hypothesis_details(story, item, styles)
    else:
        story.append(_paragraph(
            "No hypothesis-specific steps were returned. Collect current, "
            "time-aligned evidence before considering a change.",
            styles["italic"],
        ))

    story.append(Paragraph("Verification Plan", styles["section"]))
    verification_items = list(dict.fromkeys(
        [
            *(
                step
                for item in all_hypotheses
                for step in item.verification_steps
            ),
            *(
                step
                for item in report.recommendations
                for step in item.verification_steps
            ),
        ]
    ))
    if verification_items:
        story.extend(_bullet_items(verification_items, styles))
    else:
        story.append(_paragraph(
            "Verify any proposed fix using new, time-aligned current observations "
            "and compare against the pre-change baseline.",
            styles["body"],
        ))

    story.append(Paragraph("Evidence Summary", styles["section"]))
    story.extend(_evidence_rows(report))

    story.append(Paragraph("Final Conclusion", styles["section"]))
    conclusion = report.conclusion
    conclusion_text = (
        conclusion.outcome
        if conclusion
        else summary.investigation_outcome
        if summary
        else report.incident_summary
    )
    story.append(_paragraph(conclusion_text, styles["body"]))
    if conclusion and conclusion.most_important_findings:
        story.append(Paragraph("What we know", styles["subsection"]))
        story.extend(_bullet_items(conclusion.most_important_findings, styles))
    uncertainty = (
        conclusion.remaining_uncertainty
        if conclusion
        else report.unresolved_issues
    )
    if uncertainty:
        story.append(Paragraph("What remains unknown", styles["subsection"]))
        story.extend(_bullet_items(uncertainty, styles))
    if conclusion and conclusion.recommended_next_steps:
        story.append(Paragraph("Next steps", styles["subsection"]))
        story.extend(_bullet_items(conclusion.recommended_next_steps, styles))
    elif report.report_status == "insufficient_evidence" or (
        decision and decision.decision_status in {"needs_more_evidence", "no_evidence"}
    ):
        story.append(_paragraph(
            "Additional investigation is required before the root cause can be confirmed.",
            styles["body"],
        ))
    if report.limitations:
        story.append(Paragraph("Limitations", styles["subsection"]))
        story.extend(_bullet_items(report.limitations, styles))
    if report.warnings:
        story.append(Paragraph("Report warnings", styles["subsection"]))
        story.extend(_bullet_items(report.warnings, styles))
    return story


def generate_investigation_pdf(
    report: InvestigationReport,
    *,
    investigation_id: UUID | str,
    incident_title: str | None = None,
    incident_description: str | None = None,
    service_name: str | None = None,
    severity: str | None = None,
    investigation_started_at: datetime | None = None,
) -> bytes:
    """Render a saved, validated report to a paginated PDF document."""
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=0.72 * inch,
        leftMargin=0.72 * inch,
        topMargin=0.62 * inch,
        bottomMargin=0.62 * inch,
        title="Incident Investigation Report",
        author="Agentic RAG IT Incident Investigator",
        subject=f"Investigation {investigation_id}",
    )
    document.build(
        _build_story(
            report,
            investigation_id,
            incident_title,
            incident_description,
            service_name,
            severity,
            investigation_started_at,
        ),
        onFirstPage=_page_decoration,
        onLaterPages=_page_decoration,
    )
    return buffer.getvalue()
