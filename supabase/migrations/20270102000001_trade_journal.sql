-- ============================================================================
-- Trade Journaling (Pengganti tampilan "Trades" -> "Jurnal")
-- Zero disruption: tabel & storage bucket sepenuhnya terpisah dari
-- `public.active_trades`, `public.signals`, dan worker Kripto/IDX.
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.journal_entries (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,

  -- Identitas & Klasifikasi
  pair TEXT NOT NULL,
  market TEXT NULL CHECK (market IN ('Crypto', 'IDX', 'Lainnya')),
  direction TEXT NOT NULL CHECK (direction IN ('LONG', 'SHORT')),
  status TEXT NOT NULL DEFAULT 'limit' CHECK (
    status IN ('watchlist', 'limit', 'running', 'risk_free', 'closed', 'cancelled')
  ),
  trade_date DATE NOT NULL DEFAULT CURRENT_DATE,

  -- Harga & Eksekusi
  entry_price NUMERIC NULL,
  second_entry NUMERIC NULL,
  second_entry_filled BOOLEAN NOT NULL DEFAULT false,
  full_tp NUMERIC NULL,
  sl_price NUMERIC NULL,
  exit_price NUMERIC NULL,

  -- Hasil & Catatan
  result_r NUMERIC NULL,
  pnl_amount NUMERIC NULL,
  entry_reason TEXT NULL,
  reference TEXT NULL,
  trade_notes TEXT NULL,

  -- Multi-Screenshot (Before / After)
  -- Format item: { "path": "user_id/entry_id/ts.png", "label": "Before" | "After" | "...", "uploaded_at": "ISO8601" }
  screenshots JSONB NOT NULL DEFAULT '[]'::jsonb,

  closed_at TIMESTAMPTZ NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_journal_entries_user_status
  ON public.journal_entries (user_id, status, trade_date DESC);

CREATE INDEX IF NOT EXISTS idx_journal_entries_user_date
  ON public.journal_entries (user_id, trade_date DESC, created_at DESC);

-- Auto-update `updated_at`
CREATE OR REPLACE FUNCTION public.touch_journal_entries_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_journal_entries_updated_at ON public.journal_entries;
CREATE TRIGGER trg_journal_entries_updated_at
  BEFORE UPDATE ON public.journal_entries
  FOR EACH ROW
  EXECUTE FUNCTION public.touch_journal_entries_updated_at();

-- Row Level Security (strictly owner-scoped)
ALTER TABLE public.journal_entries ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "journal_entries_owner_all" ON public.journal_entries;
CREATE POLICY "journal_entries_owner_all"
  ON public.journal_entries
  FOR ALL
  TO authenticated
  USING (auth.uid() = user_id)
  WITH CHECK (auth.uid() = user_id);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.journal_entries TO authenticated;

-- Private Storage Bucket `journal-screenshots`
INSERT INTO storage.buckets (id, name, public)
VALUES ('journal-screenshots', 'journal-screenshots', false)
ON CONFLICT (id) DO NOTHING;

DROP POLICY IF EXISTS "journal_screenshots_owner_select" ON storage.objects;
CREATE POLICY "journal_screenshots_owner_select"
  ON storage.objects FOR SELECT TO authenticated
  USING (
    bucket_id = 'journal-screenshots'
    AND (storage.foldername(name))[1] = auth.uid()::text
  );

DROP POLICY IF EXISTS "journal_screenshots_owner_insert" ON storage.objects;
CREATE POLICY "journal_screenshots_owner_insert"
  ON storage.objects FOR INSERT TO authenticated
  WITH CHECK (
    bucket_id = 'journal-screenshots'
    AND (storage.foldername(name))[1] = auth.uid()::text
  );

DROP POLICY IF EXISTS "journal_screenshots_owner_update" ON storage.objects;
CREATE POLICY "journal_screenshots_owner_update"
  ON storage.objects FOR UPDATE TO authenticated
  USING (
    bucket_id = 'journal-screenshots'
    AND (storage.foldername(name))[1] = auth.uid()::text
  )
  WITH CHECK (
    bucket_id = 'journal-screenshots'
    AND (storage.foldername(name))[1] = auth.uid()::text
  );

DROP POLICY IF EXISTS "journal_screenshots_owner_delete" ON storage.objects;
CREATE POLICY "journal_screenshots_owner_delete"
  ON storage.objects FOR DELETE TO authenticated
  USING (
    bucket_id = 'journal-screenshots'
    AND (storage.foldername(name))[1] = auth.uid()::text
  );
