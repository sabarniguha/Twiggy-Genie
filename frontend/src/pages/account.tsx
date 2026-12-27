import { FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, groqKey, Meta, Profile, token } from "../api";
import { ErrorNote, useLoad } from "../ui";

export function Landing() {
  const start = token.get() ? "/genie" : "/signup";
  return (
    <div className="flex flex-col gap-12 py-8">
      <section className="grid items-center gap-10 md:grid-cols-2">
        <div>
          <h1 className="text-5xl leading-[1.05] font-extrabold md:text-6xl">Say what you're craving. <span className="text-coral">Genie orders it.</span></h1>
          <p className="mt-4 max-w-md text-lg text-ink/70">Your diet and allergies are checked on every dish, and nothing is ordered until you say yes.</p>
          <div className="mt-6 flex gap-3">
            <Link to={start} className="btn-primary !px-6 !py-3">Start ordering</Link>
            <Link to="/restaurants" className="btn-ghost !px-6 !py-3">Browse restaurants</Link>
          </div>
        </div>
        <div className="card flex rotate-1 flex-col gap-3 p-6">
          <p className="self-end rounded-2xl rounded-br-sm bg-ink px-4 py-2 text-white">Something spicy under ₹300, no peanuts, I'm vegetarian</p>
          <p className="self-start rounded-2xl rounded-bl-sm bg-cream px-4 py-2">Found safe picks. Which one shall I add?</p>
          <p className="self-end rounded-2xl rounded-br-sm bg-ink px-4 py-2 text-white">The first one</p>
          <p className="self-start rounded-2xl rounded-bl-sm border-2 border-coral px-4 py-2">Here's your preview. <b>Place this order?</b></p>
        </div>
      </section>
      <section className="grid gap-4 md:grid-cols-3">
        {[["120 restaurants", "3,000 dishes across six cities."], ["Guardrails in code", "Veg, Jain, egg and allergen rules are enforced by the server."],
          ["Works over MCP", "Connect your own AI client to /mcp with your token."]].map(([h, p]) => (
          <div key={h} className="card p-5"><h3 className="text-lg font-semibold">{h}</h3><p className="text-ink/70">{p}</p></div>
        ))}
      </section>
    </div>
  );
}

function ProfileFields({ value, set, meta }: { value: any; set: (v: any) => void; meta?: Meta }) {
  const field = (k: string) => ({ value: value[k] ?? "", onChange: (e: any) => set({ ...value, [k]: e.target.value }) });
  return (
    <>
      <label>Name<input className="field" required {...field("name")} /></label>
      <label>Address<input className="field" {...field("address")} /></label>
      <div className="grid grid-cols-2 gap-3">
        <label>City<select className="field" {...field("city")}>{(meta?.cities ?? [value.city]).map((c) => <option key={c}>{c}</option>)}</select></label>
        <label>Diet<select className="field" {...field("diet")}>{["veg", "nonveg", "jain", "eggetarian"].map((d) => <option key={d}>{d}</option>)}</select></label>
      </div>
      <label>Default budget (₹)<input className="field" type="number" min={1} required {...field("budget")} /></label>
      <fieldset>
        <legend>Allergens</legend>
        <div className="mt-1 flex flex-wrap gap-2">
          {meta?.allergens.map((a) => {
            const on = value.allergens.includes(a);
            return <button type="button" key={a} aria-pressed={on} className={on ? "btn bg-ink text-white" : "btn-ghost"}
              onClick={() => set({ ...value, allergens: on ? value.allergens.filter((x: string) => x !== a) : [...value.allergens, a] })}>{a.replace("_", " ")}</button>;
          })}
        </div>
      </fieldset>
    </>
  );
}

export function Signup() {
  const { data: meta } = useLoad<Meta>("/meta");
  const [v, set] = useState({ name: "", email: "", password: "", address: "", city: "Bengaluru", diet: "veg", budget: 500, allergens: [] as string[] });
  const [error, setError] = useState("");
  const [code, setCode] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    api<{ token: string; recovery_code: string }>("/auth/register", "POST", { ...v, budget: Number(v.budget) })
      .then((r) => { token.set(r.token); setCode(r.recovery_code); }).catch((x) => setError(x.message));
  };
  if (code) return <RecoveryCode code={code} />;
  return (
    <form onSubmit={submit} className="card mx-auto flex max-w-lg flex-col gap-3 p-6">
      <h1 className="text-2xl font-extrabold">Create your account</h1>
      <label>Email<input className="field" type="email" required value={v.email} onChange={(e) => set({ ...v, email: e.target.value })} /></label>
      <label>Password (8+ characters)<input className="field" type="password" minLength={8} required value={v.password} onChange={(e) => set({ ...v, password: e.target.value })} /></label>
      <ProfileFields value={v} set={set} meta={meta} />
      <ErrorNote text={error} />
      <button className="btn-primary">Sign up</button>
    </form>
  );
}

function RecoveryCode({ code }: { code: string }) {
  const navigate = useNavigate();
  return (
    <div className="card mx-auto flex max-w-sm flex-col gap-3 p-6">
      <h1 className="text-2xl font-extrabold">Save your recovery code</h1>
      <p className="text-sm">It is the only way to reset a forgotten password, and it is shown once.</p>
      <code className="rounded-xl bg-cream p-3 text-center text-lg break-all select-all">{code}</code>
      <button className="btn-primary" onClick={() => navigate("/genie")}>I saved it</button>
    </div>
  );
}

export function Login() {
  const [email, setEmail] = useState(""), [password, setPassword] = useState(""), [error, setError] = useState("");
  const [forgot, setForgot] = useState(false), [recovery, setRecovery] = useState(""), [newCode, setNewCode] = useState("");
  const navigate = useNavigate();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const request = forgot
      ? api<{ token: string; recovery_code: string }>("/auth/reset", "POST", { email, recovery_code: recovery, new_password: password })
      : api<{ token: string; recovery_code?: string }>("/auth/login", "POST", { email, password });
    request.then((r) => { token.set(r.token); r.recovery_code ? setNewCode(r.recovery_code) : navigate("/genie"); })
      .catch((x) => setError(x.message));
  };
  if (newCode) return <RecoveryCode code={newCode} />;
  return (
    <form onSubmit={submit} className="card mx-auto flex max-w-sm flex-col gap-3 p-6">
      <h1 className="text-2xl font-extrabold">{forgot ? "Reset password" : "Welcome back"}</h1>
      <label>Email<input className="field" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
      {forgot && <label>Recovery code<input className="field" required value={recovery} onChange={(e) => setRecovery(e.target.value)} /></label>}
      <label>{forgot ? "New password (8+ characters)" : "Password"}<input className="field" type="password" required minLength={forgot ? 8 : undefined} value={password} onChange={(e) => setPassword(e.target.value)} /></label>
      <ErrorNote text={error} />
      <button className="btn-primary">{forgot ? "Reset and log in" : "Log in"}</button>
      <button type="button" className="text-sm text-ink/60" onClick={() => { setForgot(!forgot); setError(""); }}>{forgot ? "Back to log in" : "Forgot password?"}</button>
      <Link to="/signup" className="text-center text-sm text-coral">New here? Sign up</Link>
    </form>
  );
}

export function ProfilePage() {
  const { data: meta } = useLoad<Meta>("/meta");
  const { data, error } = useLoad<Profile>("/profile");
  const [v, set] = useState<Profile>();
  const [note, setNote] = useState("");
  const [key, setKey] = useState(groqKey.get());
  const value = v ?? data;
  const [current, setCurrent] = useState(""), [next, setNext] = useState(""), [code, setCode] = useState("");
  const [security, setSecurity] = useState("");
  const run = (p: Promise<unknown>) => { setSecurity(""); p.catch((x) => setSecurity(x.message)); };
  if (!value) return <ErrorNote text={error} />;
  const save = (e: FormEvent) => {
    e.preventDefault();
    const { name, address, city, diet, budget, allergens, require_approval } = value;
    api<Profile>("/profile", "PATCH", { name, address, city, diet, allergens, require_approval, budget: Number(budget) })
      .then((p) => { set(p); setNote("Profile saved."); }).catch((x) => setNote(x.message));
  };
  return (
    <div className="mx-auto flex max-w-lg flex-col gap-4">
      <form onSubmit={save} className="card flex flex-col gap-3 p-6">
        <h1 className="text-2xl font-extrabold">Your profile</h1>
        <p className="text-sm text-ink/60">{value.email}</p>
        <ProfileFields value={value} set={set} meta={meta} />
        <label className="flex gap-2 text-sm"><input type="checkbox" checked={value.require_approval} onChange={(e) => set({ ...value, require_approval: e.target.checked })} />Orders placed by external AI apps need my approval on the Cart page</label>
        <button className="btn-primary">Save profile</button>
        {note && <p role="status" className="text-sm">{note}</p>}
      </form>
      <div className="card flex flex-col gap-2 p-6">
        <h2 className="text-lg font-semibold">Groq API key</h2>
        <p className="text-sm text-ink/60">{meta?.groq_configured ? `This server already has a key (model ${meta.groq_model}).` : "Genie runs in built-in mode. Add a key to use the Groq model."} A key entered here stays in this browser tab and is never saved on the server.</p>
        <input className="field" type="password" placeholder="gsk_..." autoComplete="off" value={key} aria-label="Groq API key"
          onChange={(e) => { setKey(e.target.value); groqKey.set(e.target.value.trim()); }} />
      </div>
      <div className="card flex flex-col gap-2 p-6">
        <h2 className="text-lg font-semibold">MCP access token</h2>
        <p className="text-sm text-ink/60">Use it as a bearer token at <code>/mcp</code>. Treat it like a password.</p>
        <button className="btn-ghost" onClick={() => run(api<{ token: string }>("/auth/mcp-token", "POST")
          .then((r) => navigator.clipboard.writeText(r.token)).then(() => setSecurity("MCP token copied.")))}>Copy MCP token</button>
      </div>
      <div className="card flex flex-col gap-2 p-6">
        <h2 className="text-lg font-semibold">Security</h2>
        <input className="field" type="password" placeholder="Current password" aria-label="Current password" value={current} onChange={(e) => setCurrent(e.target.value)} />
        <input className="field" type="password" placeholder="New password (8+ characters)" aria-label="New password" value={next} onChange={(e) => setNext(e.target.value)} />
        <button className="btn-ghost" onClick={() => run(api<{ token: string }>("/auth/password", "POST", { password: current, new_password: next })
          .then((r) => { token.set(r.token); setSecurity("Password changed. Other sessions are signed out."); }))}>Change password</button>
        <button className="btn-ghost" onClick={() => run(api<{ recovery_code: string }>("/auth/recovery-code", "POST", { password: current })
          .then((r) => setCode(r.recovery_code)))}>New recovery code</button>
        {code && <code className="rounded-xl bg-cream p-3 break-all select-all">{code}</code>}
        <button className="btn-ghost" onClick={() => run(api("/auth/revoke", "POST").then(() => { token.set(null); location.assign("/login"); }))}>Sign out everywhere</button>
        {security && <p role="status" className="text-sm">{security}</p>}
      </div>
    </div>
  );
}
