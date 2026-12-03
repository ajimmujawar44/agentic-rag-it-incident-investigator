import { useRef, useState } from "react";
import { Download, LoaderCircle } from "lucide-react";
import {
  downloadInvestigationReportPdf,
  getErrorMessage,
} from "../../services/api.js";

export default function DownloadPdfButton({ investigationId }) {
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState("");
  const activeRequest = useRef(false);

  async function downloadReport() {
    if (activeRequest.current) return;
    activeRequest.current = true;
    setDownloading(true);
    setError("");
    let objectUrl;
    try {
      const { blob, filename } = await downloadInvestigationReportPdf(investigationId);
      objectUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = filename;
      link.hidden = true;
      document.body.appendChild(link);
      link.click();
      link.remove();
    } catch (requestError) {
      setError(getErrorMessage(requestError));
    } finally {
      if (objectUrl) {
        window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
      }
      activeRequest.current = false;
      setDownloading(false);
    }
  }

  return (
    <div className="pdf-download-control">
      <button
        type="button"
        className="button button-secondary"
        onClick={downloadReport}
        disabled={downloading}
        aria-busy={downloading}
      >
        {downloading
          ? <><LoaderCircle size={14} className="spin" /> Preparing PDF…</>
          : <><Download size={14} /> Download PDF Report</>}
      </button>
      {error && <span className="pdf-download-error" role="alert">{error}</span>}
    </div>
  );
}
