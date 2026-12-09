CREATE TABLE public.versions (
    id smallint NOT NULL,
    edition text NOT NULL,
    data_version integer,
    released_at timestamp with time zone,
    breaks_compatibility boolean DEFAULT false NOT NULL,
    label text NOT NULL,
    release_kind text DEFAULT 'release'::text NOT NULL,
    sort_order integer NOT NULL,
    CONSTRAINT versions_edition_check CHECK ((edition = ANY (ARRAY['Java'::text, 'Bedrock'::text]))),
    CONSTRAINT versions_kind_check CHECK ((((release_kind = 'release'::text) AND (label ~ '^[0-9]+[.][0-9]+[.][0-9]+$'::text)) OR ((release_kind = 'beta'::text) AND (edition = 'Java'::text) AND (label ~ '^Beta [0-9]+[.][0-9]+([.][0-9]+)?(_[0-9]+)?$'::text))))
);

COMMENT ON TABLE public.versions IS 'A version of Minecraft that a build is compatible with.';

COMMENT ON COLUMN public.versions.data_version IS 'Minecraft''s world-format number, used when retargeting schematics.

None means no data version is recorded. Bedrock and early Java releases do not
have one.';

ALTER TABLE ONLY public.versions ALTER COLUMN id SET DEFAULT nextval('public.versions_id_seq'::regclass);

ALTER TABLE ONLY public.versions
    ADD CONSTRAINT versions_edition_id_key UNIQUE (edition, id);

ALTER TABLE ONLY public.versions
    ADD CONSTRAINT versions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.versions
    ADD CONSTRAINT versions_sort_order_key UNIQUE (edition, sort_order);

CREATE UNIQUE INDEX versions_label_key ON public.versions USING btree (edition, lower(label));

CREATE TRIGGER touch_record_listing_revision AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON public.versions FOR EACH STATEMENT EXECUTE FUNCTION public.touch_record_listing_revision();

CREATE TRIGGER versions_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.versions FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER versions_enqueue_search AFTER INSERT OR DELETE OR UPDATE ON public.versions FOR EACH ROW EXECUTE FUNCTION public.enqueue_metadata_search_projection();

CREATE TRIGGER versions_reject_truncate BEFORE TRUNCATE ON public.versions FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

