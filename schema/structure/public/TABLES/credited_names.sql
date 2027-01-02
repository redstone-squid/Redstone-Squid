CREATE TABLE public.credited_names (
    id integer NOT NULL,
    name text NOT NULL,
    normalized_name text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT credited_names_normalized_name_folded CHECK (((normalized_name = btrim(normalized_name)) AND (normalized_name !~ '[A-Z]'::text)))
);

COMMENT ON TABLE public.credited_names IS 'A searchable spelling shared by build credits. Ownership is recorded on each credit.';

ALTER TABLE ONLY public.credited_names ALTER COLUMN id SET DEFAULT nextval('public.credited_names_id_seq'::regclass);

ALTER TABLE ONLY public.credited_names
    ADD CONSTRAINT credited_names_normalized_name_key UNIQUE (normalized_name);

ALTER TABLE ONLY public.credited_names
    ADD CONSTRAINT credited_names_pkey PRIMARY KEY (id);

CREATE INDEX credited_names_normalized_name_prefix_idx ON public.credited_names USING btree (normalized_name text_pattern_ops);

CREATE TRIGGER credited_names_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.credited_names FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER credited_names_enqueue_search AFTER INSERT OR DELETE OR UPDATE ON public.credited_names FOR EACH ROW EXECUTE FUNCTION public.enqueue_metadata_search_projection();

CREATE TRIGGER credited_names_reject_truncate BEFORE TRUNCATE ON public.credited_names FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

