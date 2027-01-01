CREATE TABLE public.build_catalogue_entries (
    build_id bigint NOT NULL,
    catalogue text NOT NULL,
    entry_id text NOT NULL,
    CONSTRAINT build_catalogue_entries_catalogue_check CHECK ((catalogue = 'fmdb'::text)),
    CONSTRAINT build_catalogue_entries_entry_id_check CHECK ((entry_id <> ''::text))
);

COMMENT ON TABLE public.build_catalogue_entries IS 'The same build in another site''s catalogue.';

COMMENT ON COLUMN public.build_catalogue_entries.catalogue IS 'An `ExternalCatalogue` value.';

COMMENT ON COLUMN public.build_catalogue_entries.entry_id IS 'The ID there, without any prefix the site shows, such as `2005` for FM-2005.';

ALTER TABLE ONLY public.build_catalogue_entries
    ADD CONSTRAINT build_catalogue_entries_entry_key UNIQUE (catalogue, entry_id);

ALTER TABLE ONLY public.build_catalogue_entries
    ADD CONSTRAINT build_catalogue_entries_pkey PRIMARY KEY (build_id, catalogue);

CREATE TRIGGER build_catalogue_entries_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.build_catalogue_entries FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_catalogue_entries_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.build_catalogue_entries FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER build_catalogue_entries_reject_truncate BEFORE TRUNCATE ON public.build_catalogue_entries FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

ALTER TABLE ONLY public.build_catalogue_entries
    ADD CONSTRAINT build_catalogue_entries_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

