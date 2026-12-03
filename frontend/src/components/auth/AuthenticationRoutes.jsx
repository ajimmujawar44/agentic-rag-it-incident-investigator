import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../../context/AuthContext.jsx";
import LoginScreen from "./LoginScreen.jsx";

export function RequireAuthentication() {
  const { accessToken } = useAuth();
  const location = useLocation();

  return accessToken
    ? <Outlet />
    : <Navigate to="/login" replace state={{ from: location }} />;
}

export function LoginRoute() {
  const { accessToken, login } = useAuth();
  const location = useLocation();

  if (accessToken) {
    return <Navigate to={location.state?.from || "/"} replace />;
  }

  return <LoginScreen onLogin={login} />;
}
