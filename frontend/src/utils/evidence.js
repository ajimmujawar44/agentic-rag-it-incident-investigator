export function classifyEvidence(evidenceReferences = []) {
  const references = Array.isArray(evidenceReferences) ? evidenceReferences : [];
  return {
    current: references.filter((item) => item?.source_classification === "current"),
    historical: references.filter((item) => item?.source_classification === "historical"),
  };
}
