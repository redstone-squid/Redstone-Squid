CREATE TABLE public.record_title_tags (
    title_id bigint NOT NULL,
    tag_role text NOT NULL,
    tag_id bigint NOT NULL,
    display_order smallint DEFAULT 0 NOT NULL,
    CONSTRAINT record_title_tags_kind_check CHECK ((tag_role = 'restriction'::text))
);

COMMENT ON TABLE public.record_title_tags IS 'A restriction the record requires, in the order its title names them.';

ALTER TABLE ONLY public.record_title_tags
    ADD CONSTRAINT record_title_tags_pkey PRIMARY KEY (title_id, tag_role, tag_id);

CREATE INDEX record_title_tags_lookup_idx ON public.record_title_tags USING btree (tag_role, tag_id);

ALTER TABLE ONLY public.record_title_tags
    ADD CONSTRAINT record_title_tags_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.record_title_tags
    ADD CONSTRAINT record_title_tags_title_id_fkey FOREIGN KEY (title_id) REFERENCES public.record_titles(id) ON DELETE CASCADE;

