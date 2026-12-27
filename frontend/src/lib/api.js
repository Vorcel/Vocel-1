import axios from "axios";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
export const API = `${BACKEND_URL}/api`;

const api = axios.create({ baseURL: API });

api.interceptors.request.use((config) => {
  const token = localStorage.getItem("token");
  const base = new URL(API, window.location.origin);
  const target = new URL(api.getUri(config), window.location.origin);
  if (target.origin !== base.origin) throw new Error("Destino externo à API do Vorcel.");
  if (token && !config.headers.Authorization) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

// 403 = autenticado mas sem permissão (o backend valida tudo). Avisa uma vez e
// pede ao AuthContext para recarregar as permissões (podem ter mudado agora).
let lastForbiddenToast = 0;
api.interceptors.response.use(
  (res) => res,
  (err) => {
    const current = localStorage.getItem("token");
    if (err.response?.status === 401 && current && err.config?.headers?.Authorization === `Bearer ${current}` && !window.location.pathname.includes("/login")) {
      localStorage.removeItem("token");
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

// Build a file URL that an <img>/<a> can load with token via query param
export function fileUrl(fileId) {
  if (!fileId) return null;
  const token = localStorage.getItem("token");
  return `${API}/files/${fileId}?auth=${token}`;
}

// Mesma ideia do fileUrl, para qualquer rota da API carregada por <iframe>/<a>
// (preview e download da proposta), que não enviam o header Authorization.
export function authedUrl(path) {
  const token = localStorage.getItem("token");
  const sep = path.includes("?") ? "&" : "?";
  return `${API}${path}${sep}auth=${token}`;
}

export default api;
