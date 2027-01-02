CREATE TABLE public.accounts (
    id integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    privacy_notice_version text,
    privacy_notice_acknowledged_at timestamp with time zone,
    public_account_id uuid DEFAULT gen_random_uuid() NOT NULL,
    revision bigint DEFAULT 1 NOT NULL,
    discord_build_indexing_enabled boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    title_baseline bigint[],
    time_zone text,
    CONSTRAINT accounts_privacy_notice_receipt_complete CHECK (((privacy_notice_version IS NULL) = (privacy_notice_acknowledged_at IS NULL))),
    CONSTRAINT accounts_revision_positive CHECK ((revision > 0)),
    CONSTRAINT accounts_tombstone_has_no_receipt CHECK (((deleted_at IS NULL) OR (privacy_notice_version IS NULL)))
);

COMMENT ON TABLE public.accounts IS 'An internal caller independent of every external identity provider.';

COMMENT ON COLUMN public.accounts.id IS 'Internal account identifier; assigned when the account is first saved.';

COMMENT ON COLUMN public.accounts.deleted_at IS 'When the owner deleted the account; the row stays as an empty tombstone for retained references.';

COMMENT ON COLUMN public.accounts.time_zone IS 'IANA name of the zone the person''s typed times are read in.';

ALTER TABLE ONLY public.accounts ALTER COLUMN id SET DEFAULT nextval('public.accounts_id_seq'::regclass);

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT accounts_id_public_account_id_key UNIQUE (id, public_account_id);

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT accounts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT accounts_public_account_id_key UNIQUE (public_account_id);

CREATE TRIGGER accounts_redact_build_history AFTER UPDATE OF deleted_at ON public.accounts FOR EACH ROW WHEN (((old.deleted_at IS NULL) AND (new.deleted_at IS NOT NULL))) EXECUTE FUNCTION public.redact_deleted_account_build_history();

