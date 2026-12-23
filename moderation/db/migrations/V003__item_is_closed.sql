/* pgmigrate-encoding: utf-8 */
ALTER TABLE public.item
    ADD COLUMN IF NOT EXISTS is_closed BOOLEAN NOT NULL DEFAULT FALSE;
