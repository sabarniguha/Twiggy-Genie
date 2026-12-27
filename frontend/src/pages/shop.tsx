import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, Cart, Dish, Meta, Order, Preview, Restaurant, token } from "../api";
import { CartLines, DishCard, ErrorNote, rupee, useLoad } from "../ui";

export function Discover() {
  const [f, setF] = useState({ city: "", cuisine: "", q: "", veg: false, max_price: "", min_rating: "", max_eta: "", min_spice: "" });
  const query = new URLSearchParams(Object.entries(f).filter(([, v]) => v).map(([k, v]) => [k, String(v)])).toString();
  const { data: meta } = useLoad<Meta>("/meta");
  const { data, error } = useLoad<Restaurant[]>(`/restaurants?${query}`);
  const bind = (k: keyof typeof f) => ({ value: f[k] as string, onChange: (e: any) => setF({ ...f, [k]: e.target.value }), "aria-label": k.replace("_", " ") });
  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-3xl font-extrabold">Restaurants</h1>
      <div className="card grid grid-cols-2 gap-2 p-3 md:grid-cols-4">
        <input className="field" placeholder="Search dish or place" {...bind("q")} />
        <select className="field" {...bind("city")}><option value="">{token.get() ? "My city" : "All cities"}</option>{meta?.cities.map((c) => <option key={c}>{c}</option>)}</select>
        <select className="field" {...bind("cuisine")}><option value="">All cuisines</option>{["South Indian", "North Indian", "Chinese", "Biryani", "Seafood", "Street Food", "Healthy", "Desserts"].map((c) => <option key={c}>{c}</option>)}</select>
        <input className="field" type="number" placeholder="Max dish price ₹" {...bind("max_price")} />
        <select className="field" {...bind("min_rating")}><option value="">Any rating</option><option value="3.5">3.5+</option><option value="4">4.0+</option><option value="4.5">4.5+</option></select>
        <select className="field" {...bind("max_eta")}><option value="">Any time</option><option value="30">30 min</option><option value="45">45 min</option><option value="60">60 min</option></select>
        <select className="field" {...bind("min_spice")}><option value="">Any spice</option><option value="3">Spicy (3+)</option><option value="5">Fiery (5)</option></select>
        <label className="flex items-center gap-2 px-2"><input type="checkbox" checked={f.veg} onChange={(e) => setF({ ...f, veg: e.target.checked })} /> Vegetarian only</label>
      </div>
      <ErrorNote text={error} />
      {data && !data.length && <p className="text-ink/60">No restaurants match. Loosen a filter.</p>}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {data?.map((r) => (
          <Link key={r.id} to={`/restaurants/${r.id}`} className="card pop p-4 transition hover:-translate-y-0.5 hover:border-coral">
            <div className="flex justify-between gap-2"><h3 className="font-semibold">{r.name}</h3><span className="text-sm font-bold">★ {r.rating}</span></div>
            <p className="text-sm text-ink/60">{r.cuisine} · {r.city} · {"₹".repeat(r.price_band)}{r.eta_minutes ? ` · ${r.eta_minutes} min` : ""}</p>
            <p className="mt-1 text-sm">{r.description}</p>
            {!r.is_open && <p className="mt-1 text-sm font-bold text-red-700">Closed, not taking orders</p>}
          </Link>
        ))}
      </div>
    </div>
  );
}

export function Menu() {
  const { id } = useParams();
  const { data, error } = useLoad<{ restaurant: Restaurant; dishes: Dish[]; hidden_for_safety: number }>(`/restaurants/${id}/menu`);
  const [note, setNote] = useState("");
  const navigate = useNavigate();
  async function add(dish: Dish, replace = false) {
    if (!token.get()) return navigate("/login");
    try {
      const cart = await api<Cart>("/cart/items", "POST", { dish_id: dish.id, quantity: 1, replace_cart: replace });
      setNote(`Added ${dish.name}. Cart total ${rupee(cart.total)}.`);
    } catch (e: any) {
      if (e.message.includes("replace_cart") && confirm("Your cart has another restaurant's items. Replace them?")) return add(dish, true);
      setNote(e.message);
    }
  }
  if (!data) return <ErrorNote text={error} />;
  const r = data.restaurant;
  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="text-3xl font-extrabold">{r.name}</h1>
        <p className="text-ink/60">{r.cuisine} · {r.city} · ★ {r.rating} · {r.open_hours}</p>
        {!r.is_open && <p className="font-bold text-red-700">Closed, not taking orders</p>}
        {data.hidden_for_safety > 0 && <p className="text-sm text-amber-800">{data.hidden_for_safety} dishes hidden because of your diet or allergies.</p>}
      </div>
      {note && <p role="status" className="card sticky top-20 flex justify-between gap-3 p-3 text-sm">{note}<Link to="/cart" className="font-bold text-coral">View cart</Link></p>}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {data.dishes.map((d) => <DishCard key={d.id} dish={d} action={r.is_open ? () => add(d) : undefined} />)}
      </div>
    </div>
  );
}

function Approval() {
  const [pending, setPending] = useState<Preview | null>(null);
  const [note, setNote] = useState("");
  useEffect(() => {
    const load = () => Promise.all([api<Preview | null>("/approvals"), api<{ require_approval: boolean }>("/profile")])
      .then(([p, me]) => setPending(me.require_approval ? p : null)).catch(() => {});
    load();
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, []);
  if (!pending) return note ? <p role="status" className="card p-4 text-sm">{note}</p> : null;
  return (
    <div className="card border-2 border-coral p-4">
      <h2 className="font-semibold">Approve for an external AI app?</h2>
      <p className="text-sm">{pending.items.map((i) => `${i.quantity} × ${i.name}`).join(", ")} from {pending.restaurant_name}, {rupee(pending.total)}. Only approve if you asked a connected AI app to order this.</p>
      <button className="btn-primary mt-2" onClick={() => api(`/approvals/${pending.confirmation_id}`, "POST")
        .then(() => { setPending(null); setNote("Approved. Tell your AI app to place the order now."); }).catch((x) => setNote(x.message))}>Approve</button>
    </div>
  );
}

export function CartPage() {
  const [cart, setCart] = useState<Cart>();
  const [preview, setPreview] = useState<Preview>();
  const [ack, setAck] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();
  useEffect(() => { api<Cart>("/cart").then(setCart).catch((e) => setError(e.message)); }, []);
  const run = (p: Promise<unknown>) => { setBusy(true); setError(""); p.catch((e) => setError(e.message)).finally(() => setBusy(false)); };
  const change = (id: string, q: number) => run(api<Cart>(`/cart/items/${id}`, "PATCH", { quantity: q }).then((c) => { setCart(c); setPreview(undefined); }));
  return (
    <div className="mx-auto flex max-w-lg flex-col gap-4">
      <h1 className="text-3xl font-extrabold">Your cart</h1>
      <Approval />
      <div className="card p-5">
        <CartLines cart={cart} change={change}>
          {!preview && <button className="btn-primary" disabled={busy} onClick={() => run(api<Preview>("/orders/preview", "POST").then((p) => { setPreview(p); setAck(false); }))}>Preview order</button>}
        </CartLines>
      </div>
      <ErrorNote text={error} />
      {preview && (
        <div className="rounded-2xl border-2 border-coral bg-white p-5">
          <h2 className="text-xl font-extrabold">Place this order for {rupee(preview.total)}?</h2>
          <p className="text-sm">Deliver to {preview.delivery_address} in about {preview.eta_minutes} min. Valid for 5 minutes.</p>
          {preview.requires_high_value_ack && (
            <label className="mt-2 flex gap-2 text-sm"><input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />I confirm this high-value order of {rupee(preview.total)} (above ₹2,000).</label>
          )}
          <div className="mt-3 flex gap-2">
            <button className="btn-primary" disabled={busy || (preview.requires_high_value_ack && !ack)}
              onClick={() => run(api<Order>("/orders", "POST", { confirmation_id: preview.confirmation_id, acknowledge_high_value: ack })
                .then((o) => navigate(`/orders/${o.order_id}`)))}>Yes, place order</button>
            <button className="btn-ghost" onClick={() => setPreview(undefined)}>No</button>
          </div>
        </div>
      )}
    </div>
  );
}

export function Orders() {
  const { data, error } = useLoad<Order[]>("/orders");
  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-3">
      <h1 className="text-3xl font-extrabold">Order history</h1>
      <ErrorNote text={error} />
      {data && !data.length && <p className="text-ink/60">No orders yet. <Link className="text-coral" to="/genie">Ask Genie.</Link></p>}
      {data?.map((o) => (
        <Link key={o.order_id} to={`/orders/${o.order_id}`} className="card flex justify-between gap-3 p-4 hover:border-coral">
          <div><b>{o.restaurant_name}</b><p className="text-sm text-ink/60">{o.items.map((i) => `${i.quantity}× ${i.name}`).join(", ")}</p></div>
          <div className="text-right"><b>{rupee(o.total)}</b><p className="text-sm">{o.status.replace(/_/g, " ")}</p></div>
        </Link>
      ))}
    </div>
  );
}

const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

export function Tracking() {
  const { id } = useParams();
  const { data: o, error, reload } = useLoad<Order>(`/orders/${id}`);
  const [note, setNote] = useState("");
  useEffect(() => { const t = setInterval(reload, 4000); return () => clearInterval(t); }, [reload]);
  if (!o) return <ErrorNote text={error} />;
  const at = STEPS.indexOf(o.status);
  return (
    <div className="card mx-auto flex max-w-lg flex-col gap-4 p-6">
      <div><h1 className="text-2xl font-extrabold">{o.restaurant_name}</h1><p className="text-sm text-ink/60">{o.order_id} · {rupee(o.total)} · about {o.eta_minutes} min</p></div>
      {o.status === "CANCELLED" ? <p className="font-bold text-red-700">Order cancelled</p> : (
        <ol className="flex flex-col gap-3">{STEPS.map((s, i) => (
          <li key={s} className="flex items-center gap-3">
            <span className={`size-4 rounded-full ${i <= at ? "bg-coral" : "bg-ink/15"} ${i === at && at < 4 ? "animate-pulse" : ""}`} />
            <span className={i <= at ? "font-bold" : "text-ink/50"}>{s.replace(/_/g, " ")}</span>
          </li>
        ))}</ol>
      )}
      <ul className="text-sm">{o.items.map((i) => <li key={i.dish_id}>{i.quantity} × {i.name}</li>)}</ul>
      {o.can_cancel && <button className="btn-ghost" onClick={() => api(`/orders/${o.order_id}/cancel`, "POST").then(reload).catch((e) => setNote(e.message))}>Cancel order</button>}
      <ErrorNote text={note} />
    </div>
  );
}
