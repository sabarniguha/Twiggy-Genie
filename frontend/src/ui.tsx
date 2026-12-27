import { ReactNode, useCallback, useEffect, useState } from "react";
import { api, Cart, Dish } from "./api";

export const rupee = (n: number) => `₹${n.toLocaleString("en-IN")}`;

export function ErrorNote({ text }: { text: string }) {
  return text ? <p role="alert" className="rounded-xl bg-red-50 px-3 py-2 text-sm text-red-800">{text}</p> : null;
}

export function useLoad<T>(path: string, deps: unknown[] = []) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const reload = useCallback(() => {
    api<T>(path).then((d) => { setData(d); setError(""); }).catch((e) => setError(e.message));
  }, [path]);
  useEffect(reload, [reload, ...deps]);
  return { data, error, reload };
}

export const VegMark = ({ type }: { type: string }) => (
  <span title={type} aria-label={type} className={`inline-block size-3 shrink-0 rounded-sm border-2 ${
    type === "veg" ? "border-green-700 bg-green-600" : type === "egg" ? "border-amber-600 bg-amber-400" : "border-red-800 bg-red-600"}`} />
);

export function DishCard({ dish, action, label = "Add" }: { dish: Dish; action?: () => void; label?: string }) {
  return (
    <div className="card pop flex flex-col gap-2 p-4">
      <div className="flex items-start gap-2">
        <VegMark type={dish.veg_type} />
        <div className="min-w-0">
          <h3 className="leading-tight font-semibold">{dish.name}</h3>
          {dish.restaurant_name && <p className="text-xs text-ink/60">{dish.restaurant_name}</p>}
        </div>
      </div>
      <p className="text-xs text-ink/60">
        ★ {dish.rating} · {"🌶".repeat(dish.spice_level) || "no heat"}{dish.eta_minutes ? ` · ${dish.eta_minutes} min` : ""}
      </p>
      {dish.allergens.length > 0 && <p className="text-xs text-ink/50">Contains {dish.allergens.join(", ").replace(/_/g, " ")}</p>}
      <div className="mt-auto flex items-center justify-between">
        <b>{rupee(dish.price)}</b>
        {action && <button className="btn-primary !py-1.5" onClick={action}>{label}</button>}
      </div>
    </div>
  );
}

export function CartLines({ cart, change, children }: { cart?: Cart; change: (id: string, q: number) => void; children?: ReactNode }) {
  if (!cart?.items.length) return <p className="text-sm text-ink/60">Your cart is empty. Ask Genie or browse restaurants.</p>;
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm font-bold">{cart.restaurant_name}</p>
      {cart.items.map((i) => (
        <div key={i.dish_id} className="flex items-center gap-2 text-sm">
          <span className="min-w-0 flex-1">{i.name}</span>
          <div className="flex items-center rounded-full border border-ink/15">
            <button aria-label={`Decrease ${i.name}`} className="px-2.5 py-1" onClick={() => change(i.dish_id, i.quantity - 1)}>−</button>
            <span className="w-5 text-center font-bold">{i.quantity}</span>
            <button aria-label={`Increase ${i.name}`} className="px-2.5 py-1" onClick={() => change(i.dish_id, i.quantity + 1)}>+</button>
          </div>
          <span className="w-16 text-right">{rupee(i.line_total)}</span>
        </div>
      ))}
      <div className="flex justify-between border-t border-dashed border-ink/20 pt-2 font-bold">
        <span>Total · {cart.eta_minutes} min</span><span>{rupee(cart.total)}</span>
      </div>
      {cart.warnings.map((w) => <p key={w} className="rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-900">{w}</p>)}
      {children}
    </div>
  );
}
