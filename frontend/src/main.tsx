import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Link, Navigate, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import "./index.css";
import { token } from "./api";
import { Landing, Login, Signup, ProfilePage } from "./pages/account";
import { Genie } from "./pages/genie";
import { CartPage, Discover, Menu, Orders, Tracking } from "./pages/shop";

function Shell() {
  useLocation();
  const navigate = useNavigate();
  const signedIn = !!token.get();
  const links = [["/genie", "Genie"], ["/restaurants", "Restaurants"], ["/cart", "Cart"], ["/orders", "Orders"], ["/profile", "Profile"]];
  const guard = (el: React.ReactNode) => (signedIn ? el : <Navigate to="/login" replace />);
  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-10 border-b border-ink/10 bg-cream/90 backdrop-blur">
        <nav className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3">
          <Link to="/" className="font-display text-xl font-extrabold tracking-tight">TWIGGY <span className="text-coral">GENIE</span></Link>
          <div className="ml-auto flex flex-wrap items-center gap-1 text-sm font-medium">
            {signedIn ? links.map(([to, label]) => (
              <NavLink key={to} to={to} className={({ isActive }) => `rounded-full px-3 py-1.5 ${isActive ? "bg-ink text-white" : "hover:text-coral"}`}>{label}</NavLink>
            )) : <><Link to="/login" className="px-3 py-1.5">Log in</Link><Link to="/signup" className="btn-primary">Sign up</Link></>}
            {signedIn && <button className="px-3 py-1.5 text-ink/50 hover:text-coral" onClick={() => { token.set(null); navigate("/"); }}>Log out</button>}
          </div>
        </nav>
      </header>
      <main className="mx-auto max-w-6xl px-4 py-6">
        <Routes>
          <Route path="/" element={<Landing />} />
          <Route path="/login" element={<Login />} />
          <Route path="/signup" element={<Signup />} />
          <Route path="/profile" element={guard(<ProfilePage />)} />
          <Route path="/genie" element={guard(<Genie />)} />
          <Route path="/restaurants" element={<Discover />} />
          <Route path="/restaurants/:id" element={<Menu />} />
          <Route path="/cart" element={guard(<CartPage />)} />
          <Route path="/orders" element={guard(<Orders />)} />
          <Route path="/orders/:id" element={guard(<Tracking />)} />
          <Route path="*" element={<Navigate to="/" />} />
        </Routes>
      </main>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(<BrowserRouter><Shell /></BrowserRouter>);
