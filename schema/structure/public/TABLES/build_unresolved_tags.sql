CREATE TABLE public.build_unresolved_tags (
    build_id bigint NOT NULL,
    kind text NOT NULL,
    normalized_name text NOT NULL,
    name text NOT NULL,
    restriction_field text,
    "position" smallint NOT NULL,
    CONSTRAINT build_unresolved_tags_field_check CHECK (((kind = 'restriction'::text) = (restriction_field IS NOT NULL))),
    CONSTRAINT build_unresolved_tags_kind_check CHECK ((kind = ANY (ARRAY['restriction'::text, 'pattern'::text, 'showcase'::text]))),
    CONSTRAINT build_unresolved_tags_name_check CHECK ((btrim(name) <> ''::text))
);

COMMENT ON TABLE public.build_unresolved_tags IS 'A tag name on a build that matches no approved tag.';

COMMENT ON COLUMN public.build_unresolved_tags.normalized_name IS 'The name as `normalize_tag_name` returns it; a build holds each one once per kind.';

COMMENT ON COLUMN public.build_unresolved_tags.name IS 'The name as it was typed.';

ALTER TABLE ONLY public.build_unresolved_tags
    ADD CONSTRAINT build_unresolved_tags_pkey PRIMARY KEY (build_id, kind, normalized_name);

CREATE INDEX build_unresolved_tags_name_idx ON public.build_unresolved_tags USING btree (kind, normalized_name);

CREATE TRIGGER build_unresolved_tags_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.build_unresolved_tags FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER build_unresolved_tags_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.build_unresolved_tags FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER build_unresolved_tags_reject_truncate BEFORE TRUNCATE ON public.build_unresolved_tags FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

ALTER TABLE ONLY public.build_unresolved_tags
    ADD CONSTRAINT build_unresolved_tags_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

