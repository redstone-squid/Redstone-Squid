CREATE TABLE public.image_mirror_host_cooldowns (
    host text NOT NULL,
    retry_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.image_mirror_host_cooldowns
    ADD CONSTRAINT image_mirror_host_cooldowns_pkey PRIMARY KEY (host);

