import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { api, Cart, Dish, Order, Preview, streamChat } from "../api";
import { CartLines, DishCard, ErrorNote, rupee } from "../ui";

type Trace = { name: string; args: object; ok?: boolean; summary?: string };
type Msg = { role: "user" | "genie"; text: string; traces: Trace[]; dishes?: Dish[]; preview?: Preview; order?: Order; notice?: string };

// Renders **bold** without injecting HTML.
const Rich = ({ text }: { text: string }) => (
  <p className="whitespace-pre-wrap">{text.split("**").map((part, i) => (i % 2 ? <b key={i}>{part}</b> : part))}</p>
);

export function Genie() {
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [cart, setCart] = useState<Cart>();
  const [error, setError] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const refresh = useCallback(() => { api<Cart>("/cart").then(setCart).catch((e) => setError(e.message)); }, []);
  useEffect(refresh, [refresh]);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }); }, [msgs]);

  async function send(text: string) {
    if (!text.trim() || busy) return;
    setBusy(true); setInput(""); setError("");
    setMsgs((m) => [...m, { role: "user", text, traces: [] }, { role: "genie", text: "", traces: [] }]);
    const patch = (fn: (m: Msg) => Msg) => setMsgs((all) => [...all.slice(0, -1), fn(all[all.length - 1])]);
    try {
      await streamChat(text, (e) => {
        if (e.type === "text") patch((m) => ({ ...m, text: m.text + e.delta }));
        if (e.type === "tool_start") patch((m) => ({ ...m, traces: [...m.traces, { name: e.name, args: e.args }] }));
        if (e.type === "tool_end") patch((m) => ({ ...m, traces: m.traces.map((t, i) => (i === m.traces.length - 1 ? { ...t, ok: e.ok, summary: e.summary } : t)) }));
        if (e.type === "dishes") patch((m) => ({ ...m, dishes: e.items }));
        if (e.type === "preview") patch((m) => ({ ...m, preview: e.preview }));
        if (e.type === "order") patch((m) => ({ ...m, order: e.order }));
        if (e.type === "notice") patch((m) => ({ ...m, notice: e.message }));
        if (e.type === "cart") setCart(e.cart);
      });
    } catch (e: any) { setError(e.message); }
    refresh();
    setBusy(false);
  }

  const change = (id: string, q: number) =>
    api<Cart>(`/cart/items/${id}`, "PATCH", { quantity: q }).then(setCart).catch((e) => setError(e.message));
  const reset = () => api("/chat", "DELETE").then(() => setMsgs([]));

  return (
    <div className="grid gap-5 lg:grid-cols-[1fr_340px]">
      <section className="card flex h-[calc(100vh-130px)] min-h-[520px] flex-col">
        <div className="flex items-center justify-between border-b border-ink/10 px-4 py-2">
          <h1 className="text-lg font-extrabold">Ask Genie</h1>
          <button className="text-sm text-ink/50 hover:text-coral" onClick={reset} disabled={busy}>New chat</button>
        </div>
        <div className="flex-1 space-y-4 overflow-y-auto p-4" aria-live="polite">
          {!msgs.length && (
            <div className="flex flex-col items-start gap-2">
              <p className="text-ink/60">Try one of these:</p>
              {["Something spicy under ₹300 in 30 minutes, no peanuts, I'm vegetarian", "A dessert under 150", "Get me a light jain lunch"].map((s) => (
                <button key={s} className="btn-ghost text-left" onClick={() => send(s)}>{s}</button>
              ))}
            </div>
          )}
          {msgs.map((m, i) => m.role === "user" ? (
            <div key={i} className="pop ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-sm bg-ink px-4 py-2 text-white">{m.text}</div>
          ) : (
            <div key={i} className="pop flex flex-col gap-2">
              {m.traces.map((t, j) => (
                <details key={j} className="w-fit max-w-full rounded-lg bg-cream px-3 py-1 text-xs">
                  <summary className="cursor-pointer">
                    {t.ok === undefined ? "⏳" : t.ok ? "✅" : "⛔"} <code className="font-bold">{t.name}</code> <span className="text-ink/60">{t.summary ?? "running…"}</span>
                  </summary>
                  <pre className="overflow-x-auto py-1">{JSON.stringify(t.args, null, 1)}</pre>
                </details>
              ))}
              {m.notice && <p className="text-xs text-amber-800">{m.notice}</p>}
              {m.text ? <div className="max-w-[92%] rounded-2xl rounded-bl-sm bg-cream px-4 py-2"><Rich text={m.text} /></div>
                : busy && i === msgs.length - 1 && <p className="animate-pulse text-ink/50">Genie is thinking…</p>}
              {m.dishes && <div className="grid gap-2 sm:grid-cols-3">{m.dishes.map((d, n) => (
                <DishCard key={d.id} dish={d} label={`Add ${n + 1}`} action={i === msgs.length - 1 ? () => send(`add ${n + 1}`) : undefined} />
              ))}</div>}
              {m.preview && (
                <div className="rounded-2xl border-2 border-coral bg-white p-4">
                  <h3 className="font-extrabold">Order preview · {rupee(m.preview.total)}</h3>
                  <p className="text-sm text-ink/70">{m.preview.restaurant_name} · {m.preview.eta_minutes} min · {m.preview.delivery_address}</p>
                  <p className="text-xs break-all text-ink/40">Confirmation {m.preview.confirmation_id}</p>
                  {i === msgs.length - 1 && !busy && (
                    <div className="mt-3 flex gap-2">
                      <button className="btn-primary" onClick={() => send("yes")}>Yes, place order</button>
                      <button className="btn-ghost" onClick={() => send("no")}>No</button>
                    </div>
                  )}
                </div>
              )}
              {i === msgs.length - 1 && !busy && m.text.includes("reply **confirm ") && (
                <button className="btn-primary w-fit" onClick={() => send(m.text.match(/confirm (\d+)/)![0])}>
                  {m.text.match(/confirm (\d+)/)![0]}
                </button>
              )}
              {m.order && <a className="btn-ghost w-fit" href={`/orders/${m.order.order_id}`}>Track {m.order.order_id}: {m.order.status}</a>}
            </div>
          ))}
          <div ref={end} />
        </div>
        <form className="flex gap-2 border-t border-ink/10 p-3" onSubmit={(e: FormEvent) => { e.preventDefault(); send(input); }}>
          <input className="field" value={input} maxLength={1000} onChange={(e) => setInput(e.target.value)} placeholder="What are you craving?" aria-label="Message Genie" />
          <button className="btn-primary" disabled={busy || !input.trim()}>Send</button>
        </form>
      </section>
      <aside className="card flex h-fit flex-col gap-3 p-4">
        <h2 className="text-lg font-extrabold">Live cart</h2>
        <ErrorNote text={error} />
        <CartLines cart={cart} change={change}>
          <button className="btn-primary" disabled={busy} onClick={() => send("checkout")}>Preview order</button>
        </CartLines>
      </aside>
    </div>
  );
}
