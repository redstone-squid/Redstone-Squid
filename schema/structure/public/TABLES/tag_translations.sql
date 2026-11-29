CREATE TABLE public.tag_translations (
    tag_id bigint NOT NULL,
    locale text NOT NULL,
    label text NOT NULL
);

COMMENT ON TABLE public.tag_translations IS 'A tag''s display name in one application locale.';

ALTER TABLE ONLY public.tag_translations
    ADD CONSTRAINT tag_translations_pkey PRIMARY KEY (tag_id, locale);

CREATE TRIGGER tag_translations_refresh AFTER INSERT OR DELETE OR UPDATE ON public.tag_translations FOR EACH ROW EXECUTE FUNCTION public.refresh_tag_translation();

ALTER TABLE ONLY public.tag_translations
    ADD CONSTRAINT tag_translations_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

