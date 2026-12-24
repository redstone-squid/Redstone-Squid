CREATE TABLE public.case_staff_role_holders (
    role_id bigint NOT NULL,
    discord_user_id bigint NOT NULL
);

COMMENT ON TABLE public.case_staff_role_holders IS 'A Discord user the bot gave the case staff role, so it knows whom to take it from.';

ALTER TABLE ONLY public.case_staff_role_holders
    ADD CONSTRAINT case_staff_role_holders_pkey PRIMARY KEY (role_id, discord_user_id);

