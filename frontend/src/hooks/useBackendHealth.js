import { useCallback, useEffect, useState } from "react";
import { checkBackendHealth } from "../services/api.js";

export function useBackendHealth() {
  const [status, setStatus] = useState("checking");
  const [lastChecked, setLastChecked] = useState(null);
  const [error, setError] = useState("");
  const [health, setHealth] = useState(null);
  const [readiness, setReadiness] = useState(null);
  const [requestId, setRequestId] = useState(null);
  const [refreshSeconds, setRefreshSeconds] = useState(() => Number(localStorage.getItem("sentinel-refresh-seconds")) || 30);

  const refresh = useCallback(async () => {
    setStatus("checking");
    const result = await checkBackendHealth();
    setStatus(result.status);
    setError(result.error || "");
    setHealth(result.health);
    setReadiness(result.readiness);
    setRequestId(result.requestId);
    setLastChecked(new Date());
  }, []);

  useEffect(() => {
    const updateInterval = () => setRefreshSeconds(Number(localStorage.getItem("sentinel-refresh-seconds")) || 30);
    window.addEventListener("sentinel-settings-change", updateInterval);
    return () => window.removeEventListener("sentinel-settings-change", updateInterval);
  }, []);

  useEffect(() => {
    refresh();
    const interval = window.setInterval(refresh, refreshSeconds * 1000);
    return () => window.clearInterval(interval);
  }, [refresh, refreshSeconds]);

  return { status, lastChecked, error, health, readiness, requestId, refresh };
}
