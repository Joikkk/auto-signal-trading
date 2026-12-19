"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { getSupabaseBrowserClient } from "@/lib/supabase";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const supabase = getSupabaseBrowserClient();
    if (!supabase) {
      setError("Supabase environment variables belum dikonfigurasi.");
      return;
    }
    setLoading(true);
    const { error: authError } = await supabase.auth.signInWithPassword({
      email,
      password,
    });
    setLoading(false);
    if (authError) {
      setError(authError.message);
      return;
    }
    router.push("/");
  };

  return (
    <main className="mx-auto flex min-h-[80dvh] max-w-md items-center justify-center px-4 py-6">
      <form
        onSubmit={handleSubmit}
        className="w-full space-y-4 rounded-xl border border-slate-800 bg-[#121826] p-5 sm:p-6"
      >
        <div>
          <h1 className="text-lg font-semibold text-slate-100">Masuk Auto-Signal</h1>
          <p className="mt-1 text-xs text-slate-400">
            Gunakan akun Supabase pribadi Anda untuk mengakses dashboard.
          </p>
        </div>

        {error && (
          <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
            {error}
          </div>
        )}

        <div className="space-y-1">
          <label className="block text-xs text-slate-400">Email</label>
          <input
            type="email"
            required
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-100 outline-none focus:border-emerald-500 sm:text-sm"
          />
        </div>

        <div className="space-y-1">
          <label className="block text-xs text-slate-400">Password</label>
          <input
            type="password"
            required
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-base text-slate-100 outline-none focus:border-emerald-500 sm:text-sm"
          />
        </div>

        <button
          type="submit"
          disabled={loading}
          className="min-h-[48px] w-full rounded-lg bg-emerald-500 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-emerald-400 active:bg-emerald-400 disabled:opacity-60"
        >
          {loading ? "Memproses..." : "Masuk"}
        </button>
      </form>
    </main>
  );
}
