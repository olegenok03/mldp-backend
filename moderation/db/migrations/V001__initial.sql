CREATE TABLE IF NOT EXISTS public.account (
    id SERIAL PRIMARY KEY,
    first_name TEXT NOT NULL,
    last_name TEXT NOT NULL,
    is_verified BOOLEAN DEFAULT FALSE NOT NULL,
    violations_qty INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS public.item (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    category INTEGER NOT NULL,
    images_qty INTEGER NOT NULL,
    seller_id INTEGER NOT NULL REFERENCES public.account(id)
);