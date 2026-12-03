import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import {
  AUTH_SESSION_EXPIRED_EVENT,
  clearAccessToken,
  requestAccessToken,
  setAccessToken,
} from "../services/api.js";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [accessToken, setAccessTokenState] = useState(null);

  const login = useCallback(async (accessCode) => {
    const result = await requestAccessToken(accessCode);
    setAccessToken(result.access_token);
    setAccessTokenState(result.access_token);
  }, []);

  const logout = useCallback(() => {
    clearAccessToken();
    setAccessTokenState(null);
  }, []);

  useEffect(() => {
    function handleSessionExpired() {
      clearAccessToken();
      setAccessTokenState(null);
    }

    window.addEventListener(AUTH_SESSION_EXPIRED_EVENT, handleSessionExpired);
    return () => window.removeEventListener(AUTH_SESSION_EXPIRED_EVENT, handleSessionExpired);
  }, []);

  const value = useMemo(() => ({ accessToken, login, logout }), [accessToken, login, logout]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used within AuthProvider");
  return context;
}
