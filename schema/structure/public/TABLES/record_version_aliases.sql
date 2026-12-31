CREATE TABLE public.record_version_aliases (
    edition text NOT NULL,
    name text NOT NULL,
    version_id smallint,
    previous_version_id smallint,
    ready_at timestamp with time zone,
    CONSTRAINT record_version_aliases_edition_check CHECK ((edition = ANY (ARRAY['Java'::text, 'Bedrock'::text]))),
    CONSTRAINT record_version_aliases_name_check CHECK (((name ~ '^[a-z][a-z0-9_-]{0,63}$'::text) AND (name <> 'all_time'::text))),
    CONSTRAINT record_version_aliases_target_check CHECK (((version_id IS NOT NULL) OR (name = 'up_to_date'::text)))
);

COMMENT ON TABLE public.record_version_aliases IS 'Edition-specific shortcuts to concrete releases.';

ALTER TABLE ONLY public.record_version_aliases
    ADD CONSTRAINT record_version_aliases_pkey PRIMARY KEY (edition, name);

CREATE TRIGGER record_version_aliases_enqueue_search_delete AFTER DELETE ON public.record_version_aliases REFERENCING OLD TABLE AS old_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_alias_search();

CREATE TRIGGER record_version_aliases_enqueue_search_insert AFTER INSERT ON public.record_version_aliases REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_alias_search();

CREATE TRIGGER record_version_aliases_enqueue_search_update AFTER UPDATE ON public.record_version_aliases REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_alias_search();

CREATE TRIGGER touch_record_listing_revision AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON public.record_version_aliases FOR EACH STATEMENT EXECUTE FUNCTION public.touch_record_listing_revision();

ALTER TABLE ONLY public.record_version_aliases
    ADD CONSTRAINT record_version_aliases_version_fkey FOREIGN KEY (edition, version_id) REFERENCES public.versions(edition, id) ON DELETE RESTRICT;

