/**
 * src/lib/supabaseClient.ts
 * =========================
 * Singleton Supabase client for the frontend.
 * Uses the PUBLISHABLE anon key (VITE_SUPABASE_ANON_KEY) — safe for browser.
 * The service role key (backend-only) must NEVER appear here.
 */

import { createClient } from '@supabase/supabase-js';

const supabaseUrl = import.meta.env.VITE_SUPABASE_URL as string;
const supabaseAnonKey = import.meta.env.VITE_SUPABASE_ANON_KEY as string;

if (!supabaseUrl || !supabaseAnonKey) {
  throw new Error(
    'Missing Supabase env vars. Ensure VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY are set in frontend/.env'
  );
}

export const supabase = createClient(supabaseUrl, supabaseAnonKey, {
  auth: {
    storage: window.sessionStorage,
  },
});
