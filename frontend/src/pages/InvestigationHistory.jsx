import { Activity } from "lucide-react";
import { Link } from "react-router-dom";
import PageHeader from "../components/common/PageHeader.jsx";
import InvestigationHistoryTable from "../components/investigation/InvestigationHistoryTable.jsx";

export default function InvestigationHistory() {
  return (
    <main className="page-content">
      <PageHeader
        eyebrow="PERSISTED INVESTIGATIONS"
        title="Investigation history"
        description="Search and reopen investigations saved by the backend."
        actions={<Link className="button button-primary" to="/investigations/new"><Activity size={15} /> New investigation</Link>}
      />
      <InvestigationHistoryTable />
    </main>
  );
}
