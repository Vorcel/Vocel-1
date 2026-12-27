import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import api, { notifySession } from "@/lib/api";
import { makeCan } from "@/lib/permissions";
import { toast } from "sonner";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null); // null = checking
  const [ready, setReady] = useState(false);

  const generation = useRef(0);
  useEffect(() => {
    localStorage.removeItem("token");
    let active = true;
    api.get("/auth/me", { skipRedirect: true })
      .then(({ data }) => { if (active) setUser(data); })
      .catch(() => { if (active) setUser(false); })
      .finally(() => { if (active) setReady(true); });
    return () => { active = false; };
  }, []);

  // Permissões mudam no servidor sem novo login (o administrador edita o
  // usuário): ao receber um 403, recarrega o /auth/me para menus e botões
  // refletirem o estado real. Limitado a uma vez a cada poucos segundos.
  const lastRefresh = useRef(0);
  const refreshMe = useCallback(async () => {
    const now = Date.now();
    if (now - lastRefresh.current < 3000) return;
    lastRefresh.current = now;
    try {
      const version = generation.current;
      const { data } = await api.get("/auth/me");
      if (version === generation.current) setUser(data);
    } catch { /* 401 já é tratado pelo interceptor */ }
  }, []);
  useEffect(() => {
    const onSession = (event) => {
      if (event.key === "vorcel:session" || event.key === null) window.location.reload();
    };
    window.addEventListener("storage", onSession);
    return () => window.removeEventListener("storage", onSession);
  }, []);

  useEffect(() => {
    const onForbidden = () => refreshMe();
    window.addEventListener("vorcel:forbidden", onForbidden);
    return () => window.removeEventListener("vorcel:forbidden", onForbidden);
  }, [refreshMe]);

  // Aceita e-mail (usuário principal) ou login (usuário interno).
  const login = async (identifier, password) => {
    await api.post("/auth/login", { login: identifier, password });
    generation.current++;
    const { data } = await api.get("/auth/me", { skipRedirect: true });
    setUser(data);
    notifySession();
    return data;
  };

  const logout = async () => {
    try {
      await api.post("/auth/logout", null, { timeout: 8000, skipRedirect: true });
    } catch (err) {
      if (err.response?.status !== 401) {
        toast.warning("Não foi possível confirmar a saída. Tente novamente.");
        return;
      }
    }
    generation.current++;
    setUser(false);
    notifySession();
  };

  // O perfil salvo (PUT /auth/profile) não traz permissões: mescla com o atual.
  const updateProfile = useCallback((profile) => setUser((u) => (u ? { ...u, ...profile, id: u.id } : u)), []);

  const perms = useMemo(() => makeCan(user), [user]);

  return (
    <AuthContext.Provider value={{ user, setUser: updateProfile, ready, login, logout, refreshMe, ...perms }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
