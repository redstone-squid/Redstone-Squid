CREATE TABLE public.notification_subscriptions (
    id bigint NOT NULL,
    account_id integer NOT NULL,
    kind text NOT NULL,
    creator_id uuid,
    filter jsonb,
    enabled boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    record_id bigint,
    record_scope text,
    search_query text,
    CONSTRAINT notification_subscriptions_creator_complete CHECK (((kind = 'creator'::text) = (creator_id IS NOT NULL))),
    CONSTRAINT notification_subscriptions_filter_complete CHECK (((kind = 'record_filter'::text) = (filter IS NOT NULL))),
    CONSTRAINT notification_subscriptions_kind_check CHECK ((kind = ANY (ARRAY['creator'::text, 'record'::text, 'record_filter'::text, 'build_search'::text]))),
    CONSTRAINT notification_subscriptions_record_complete CHECK (((kind = 'record'::text) = (record_id IS NOT NULL))),
    CONSTRAINT notification_subscriptions_record_scope_complete CHECK (((record_id IS NULL) = (record_scope IS NULL))),
    CONSTRAINT notification_subscriptions_search_complete CHECK (((kind = 'build_search'::text) = (search_query IS NOT NULL)))
);

COMMENT ON TABLE public.notification_subscriptions IS 'A creator, exact record, or structured record-filter subscription.';

COMMENT ON COLUMN public.notification_subscriptions.record_scope IS 'all_time, an alias name or a release ID; set for record follows.';

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_pkey PRIMARY KEY (id);

CREATE INDEX notification_subscriptions_account_idx ON public.notification_subscriptions USING btree (account_id, created_at);

CREATE INDEX notification_subscriptions_creator_idx ON public.notification_subscriptions USING btree (creator_id);

CREATE UNIQUE INDEX notification_subscriptions_creator_key ON public.notification_subscriptions USING btree (account_id, creator_id) WHERE (enabled AND (creator_id IS NOT NULL));

CREATE UNIQUE INDEX notification_subscriptions_filter_key ON public.notification_subscriptions USING btree (account_id, kind, filter) WHERE (enabled AND (filter IS NOT NULL));

CREATE INDEX notification_subscriptions_record_idx ON public.notification_subscriptions USING btree (record_id);

CREATE UNIQUE INDEX notification_subscriptions_record_key ON public.notification_subscriptions USING btree (account_id, record_id, record_scope) WHERE (enabled AND (record_id IS NOT NULL));

CREATE UNIQUE INDEX notification_subscriptions_search_key ON public.notification_subscriptions USING btree (account_id, search_query) WHERE (enabled AND (search_query IS NOT NULL));

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

