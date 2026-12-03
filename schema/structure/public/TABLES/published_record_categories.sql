CREATE TABLE public.published_record_categories (
    category_key text NOT NULL,
    build_kind text NOT NULL,
    catalogue_order bigint[] NOT NULL,
    criteria text[] NOT NULL,
    changed_at timestamp with time zone NOT NULL,
    door_width integer,
    door_height integer,
    door_depth integer,
    id bigint NOT NULL,
    version_id smallint
);

COMMENT ON TABLE public.published_record_categories IS 'One live category in a catalogue version scope.';

COMMENT ON COLUMN public.published_record_categories.door_depth IS '1 for a flat opening; null for other kinds.';

ALTER TABLE ONLY public.published_record_categories
    ADD CONSTRAINT published_record_categories_identity_key UNIQUE NULLS NOT DISTINCT (version_id, category_key);

ALTER TABLE ONLY public.published_record_categories
    ADD CONSTRAINT published_record_categories_pkey PRIMARY KEY (id);

CREATE INDEX published_categories_catalogue_idx ON public.published_record_categories USING btree (version_id, build_kind, catalogue_order, category_key);

CREATE CONSTRAINT TRIGGER invalidate_record_choice_cache AFTER INSERT OR DELETE OR UPDATE ON public.published_record_categories DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.invalidate_record_choice_cache();

CREATE TRIGGER truncate_record_choice_cache AFTER TRUNCATE ON public.published_record_categories FOR EACH STATEMENT EXECUTE FUNCTION public.invalidate_record_choice_cache();

ALTER TABLE ONLY public.published_record_categories
    ADD CONSTRAINT published_record_categories_version_id_fkey FOREIGN KEY (version_id) REFERENCES public.versions(id) ON DELETE RESTRICT;

