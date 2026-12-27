import axios from "axios";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
export const API = `${BACKEND_URL}/api`;

const api = axios.create({ baseURL: API, withCredentials: true });

api.interceptors.request.use((config) => {
  const base = new URL(API, window.location.origin);
  const target = new URL(api.getUri(config), window.location.origin);
  if (target.origin !== base.origin) throw new Error("Destino externo à API do Vorcel.");
  return config;
});

// 403 = autenticado mas sem permissão (o backend valida tudo). Avisa uma vez e
// pede ao AuthContext para recarregar as permissões (podem ter mudado agora).
let lastForbiddenToast = 0;
api.interceptors.response.use(
  (res) => res,
  (err) => {
    if (err.response?.status === 401 && !err.config?.skipRedirect && window.location.pathname !== "/login") {
      window.location.href = "/login";
    }
    if (err.response?.status === 403 && err.response?.data?.detail?.code === "forbidden") {
      window.dispatchEvent(new Event("vorcel:forbidden"));
      const now = Date.now();
      if (now - lastForbiddenToast > 2500 && (err.config?.method || "get") !== "get") {
        lastForbiddenToast = now;
        import("sonner").then(({ toast }) => toast.error(err.response.data.detail.msg || "Você não tem permissão para esta ação."));
      }
    }
    return Promise.reject(err);
  }
);

export function formatApiError(detail) {
  if (detail == null) return "Algo deu errado. Tente novamente.";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return detail.map((e) => (e && typeof e.msg === "string" ? e.msg : JSON.stringify(e))).join(" ");
  if (detail && typeof detail.msg === "string") return detail.msg;
  return String(detail);
}

// O navegador anexa o cookie somente ao destino da API.
export function fileUrl(fileId) {
  return fileId ? `${API}/files/${encodeURIComponent(fileId)}` : null;
}

export function proposalUrl(bidId, pid, format) {
  if (!bidId) return null;
  const query = new URLSearchParams();
  if (format) query.set("format", format);
  if (pid) query.set("pid", pid);
  const route = format ? "download" : "preview.pdf";
  return `${API}/bids/${encodeURIComponent(bidId)}/proposta/${route}${query.toString() ? "?" + query : ""}`;
}

export function notifySession() {
  localStorage.setItem("vorcel:session", String(Date.now()));
}

export default api;
