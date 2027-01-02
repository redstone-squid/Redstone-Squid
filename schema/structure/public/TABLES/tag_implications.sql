CREATE TABLE public.tag_implications (
    source_tag_id bigint NOT NULL,
    target_tag_id bigint NOT NULL,
    build_kind text NOT NULL,
    CONSTRAINT tag_implications_distinct_check CHECK ((source_tag_id <> target_tag_id))
);

COMMENT ON TABLE public.tag_implications IS 'A tag that is true of every build of one kind with another tag.';

ALTER TABLE ONLY public.tag_implications
    ADD CONSTRAINT tag_implications_pkey PRIMARY KEY (source_tag_id, target_tag_id, build_kind);

CREATE INDEX tag_implications_target_idx ON public.tag_implications USING btree (target_tag_id);

CREATE TRIGGER tag_implications_enqueue_records_delete AFTER DELETE ON public.tag_implications FOR EACH ROW EXECUTE FUNCTION public.enqueue_record_tag_change();

CREATE TRIGGER tag_implications_enqueue_records_insert AFTER INSERT ON public.tag_implications FOR EACH ROW EXECUTE FUNCTION public.enqueue_record_tag_change();

ALTER TABLE ONLY public.tag_implications
    ADD CONSTRAINT tag_implications_source_fkey FOREIGN KEY (source_tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tag_implications
    ADD CONSTRAINT tag_implications_target_fkey FOREIGN KEY (target_tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

