CREATE TABLE public.collection_entries (
    id uuid NOT NULL,
    collection_id uuid NOT NULL,
    "position" integer NOT NULL,
    note text,
    build_id bigint,
    record_id bigint,
    creator_id integer,
    tag_id bigint,
    CONSTRAINT collection_entries_target CHECK ((num_nonnulls(build_id, record_id, creator_id, tag_id) = 1))
);

COMMENT ON TABLE public.collection_entries IS 'One position and note referring to a single catalogue object.';

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_order UNIQUE (collection_id, "position") DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_pkey PRIMARY KEY (id);

CREATE INDEX ix_collection_entries_build_id ON public.collection_entries USING btree (build_id);

CREATE INDEX ix_collection_entries_creator_id ON public.collection_entries USING btree (creator_id);

CREATE INDEX ix_collection_entries_record_id ON public.collection_entries USING btree (record_id);

CREATE INDEX ix_collection_entries_tag_id ON public.collection_entries USING btree (tag_id);

CREATE TRIGGER collection_entry_removed AFTER DELETE ON public.collection_entries FOR EACH ROW EXECUTE FUNCTION public.bump_collection_membership_revision();

CREATE TRIGGER collection_entry_retargeted AFTER UPDATE OF build_id, record_id, creator_id, tag_id ON public.collection_entries FOR EACH ROW WHEN (((((old.build_id IS DISTINCT FROM new.build_id) OR (old.record_id IS DISTINCT FROM new.record_id)) OR (old.creator_id IS DISTINCT FROM new.creator_id)) OR (old.tag_id IS DISTINCT FROM new.tag_id))) EXECUTE FUNCTION public.bump_collection_membership_revision();

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_collection_id_fkey FOREIGN KEY (collection_id) REFERENCES public.collections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_creator_id_fkey FOREIGN KEY (creator_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collection_entries
    ADD CONSTRAINT collection_entries_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.tag_definitions(id) ON DELETE CASCADE;

