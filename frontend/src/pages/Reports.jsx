import { Archive, FileText } from "lucide-react";
import { Link } from "react-router-dom";
import PageHeader from "../components/common/PageHeader.jsx";
import InvestigationHistoryTable from "../components/investigation/InvestigationHistoryTable.jsx";

export default function Reports() {
  return (
    <main className="page-content">
      <PageHeader
        eyebrow="PERSISTED REPORTS"
        title="Saved reports"
        description="Investigation reports stored by the backend and available across browser sessions."
        actions={<Link className="button button-secondary" to="/reports/source"><Archive size={14} /> Historical postmortems</Link>}
      />
      <div className="report-history-callout">
        <FileText size={17} />
        <span>Only completed investigations with a saved report appear here.</span>
      </div>
      <InvestigationHistoryTable hasReport />
    </main>
  );
}
