CREATE TABLE public.creator_handles (
    id bigint NOT NULL,
    creator_id integer NOT NULL,
    platform text NOT NULL,
    value text NOT NULL,
    stable_id text,
    key text NOT NULL,
    label text,
    is_public boolean DEFAULT true NOT NULL,
    "position" smallint DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT creator_handles_label_length CHECK (((label IS NULL) OR ((char_length(label) >= 1) AND (char_length(label) <= 32)))),
    CONSTRAINT creator_handles_platform_check CHECK ((platform = ANY (ARRAY['discord'::text, 'java'::text, 'bedrock'::text, 'youtube'::text, 'github'::text, 'website'::text]))),
    CONSTRAINT creator_handles_value_length CHECK (((char_length(value) >= 1) AND (char_length(value) <= 2048)))
);

COMMENT ON TABLE public.creator_handles IS 'Where a creator can be found elsewhere, as far as anyone has said.

A linked `AccountIdentity` is already a verified handle and has no row here, so nothing can disagree
with it. Linking one removes the row it confirms.';

COMMENT ON COLUMN public.creator_handles.stable_id IS 'The platform''s permanent ID. Credits naming it belong to this creator.';

COMMENT ON COLUMN public.creator_handles.key IS 'What two spellings of the same handle share (`Handle.key`).';

COMMENT ON COLUMN public.creator_handles.label IS 'The name the owner gave a link.';

COMMENT ON COLUMN public.creator_handles.is_public IS 'Whether anyone may see it. Staff-only handles attribute no credits publicly.';

ALTER TABLE ONLY public.creator_handles
    ADD CONSTRAINT creator_handles_creator_key UNIQUE (creator_id, platform, key);

ALTER TABLE ONLY public.creator_handles
    ADD CONSTRAINT creator_handles_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.creator_handles
    ADD CONSTRAINT creator_handles_platform_stable_id_key UNIQUE (platform, stable_id);

CREATE INDEX creator_handles_key_idx ON public.creator_handles USING btree (platform, key);

CREATE TRIGGER creator_handles_enqueue_credited_builds AFTER INSERT OR DELETE OR UPDATE OF creator_id, platform, stable_id, is_public ON public.creator_handles FOR EACH ROW EXECUTE FUNCTION public.enqueue_handle_credited_builds();

ALTER TABLE ONLY public.creator_handles
    ADD CONSTRAINT creator_handles_creator_id_fkey FOREIGN KEY (creator_id) REFERENCES public.creators(id) ON DELETE CASCADE;

