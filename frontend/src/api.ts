// Set VITE_API_URL only when the frontend is hosted separately from the API.
export const API = (import.meta.env.VITE_API_URL ?? "").replace(/\/$/, "");

export type Dish = { id: string; restaurant_id: string; name: string; veg_type: string; spice_level: number;
  allergens: string[]; price: number; rating: number; eta_minutes?: number; restaurant_name?: string };
export type Restaurant = { id: string; name: string; city: string; cuisine: string; description: string;
  rating: number; is_open: boolean; price_band: number; eta_minutes?: number; open_hours: string };
export type Cart = { restaurant_name: string | null; total: number; eta_minutes: number; warnings: string[];
  items: { dish_id: string; name: string; price: number; quantity: number; line_total: number }[] };
export type Preview = Cart & { confirmation_id: string; expires_at: number; delivery_address: string;
  requires_high_value_ack: boolean };
export type Order = { order_id: string; status: string; restaurant_name: string; total: number; eta_minutes: number;
  delivery_address: string; created_at: number; can_cancel: boolean;
  items: { dish_id: string; name: string; price: number; quantity: number }[] };
export type Profile = { name: string; email: string; address: string; city: string; diet: string;
  allergens: string[]; budget: number; require_approval: boolean };
export type Meta = { cities: string[]; diets: string[]; allergens: string[]; groq_configured: boolean; groq_model: string };

export const token = {
  get: () => { try { return localStorage.getItem("tg_token"); } catch { return null; } },
  set: (t: string | null) => { try { t ? localStorage.setItem("tg_token", t) : localStorage.removeItem("tg_token"); } catch {} },
};
// The optional personal Groq key lives only in this tab and is sent per chat request.
export const groqKey = {
  get: () => { try { return sessionStorage.getItem("tg_groq") ?? ""; } catch { return ""; } },
  set: (k: string) => { try { k ? sessionStorage.setItem("tg_groq", k) : sessionStorage.removeItem("tg_groq"); } catch {} },
};

function headers(extra: Record<string, string> = {}) {
  const t = token.get();
  return { "Content-Type": "application/json", ...(t ? { Authorization: `Bearer ${t}` } : {}), ...extra };
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const res = await fetch(`${API}/api${path}`, { method, headers: headers(), body: body ? JSON.stringify(body) : undefined });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && token.get()) { token.set(null); location.assign("/login"); }
    const detail = Array.isArray(data.detail) ? data.detail.map((d: any) => `${d.loc?.at(-1)}: ${d.msg}`).join("; ") : data.detail;
    throw new Error(data.message ?? detail ?? `Request failed (${res.status})`);
  }
  return data as T;
}

export async function streamChat(message: string, onEvent: (e: any) => void) {
  const key = groqKey.get();
  const res = await fetch(`${API}/api/chat`, { method: "POST", headers: headers(key ? { "X-Groq-Api-Key": key } : {}),
    body: JSON.stringify({ message }) });
  if (!res.ok || !res.body) throw new Error(`Chat failed (${res.status})`);
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop()!;
    for (const part of parts) if (part.startsWith("data: ")) onEvent(JSON.parse(part.slice(6)));
  }
}
