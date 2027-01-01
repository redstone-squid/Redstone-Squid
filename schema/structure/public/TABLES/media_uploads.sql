CREATE TABLE public.media_uploads (
    id uuid NOT NULL,
    draft_id uuid,
    kind text NOT NULL,
    source_content_type text NOT NULL,
    source_byte_size bigint NOT NULL,
    source_sha256 text NOT NULL,
    source_object_key text NOT NULL,
    raw_deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    attachment_id uuid,
    CONSTRAINT media_uploads_content_type_length CHECK (((char_length(source_content_type) >= 1) AND (char_length(source_content_type) <= 255))),
    CONSTRAINT media_uploads_kind_check CHECK ((kind = ANY (ARRAY['image'::text, 'video'::text]))),
    CONSTRAINT media_uploads_original_kept CHECK (((draft_id IS NOT NULL) OR ((attachment_id IS NOT NULL) AND (raw_deleted_at IS NOT NULL)))),
    CONSTRAINT media_uploads_source_sha256_check CHECK ((source_sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT media_uploads_source_size_positive CHECK ((source_byte_size > 0))
);

COMMENT ON TABLE public.media_uploads IS 'Immutable raw-upload metadata used to verify worker input.';

COMMENT ON COLUMN public.media_uploads.draft_id IS 'Null for an original processed once for every build that may show it.

The worker reads it in place, so raw_deleted_at is set from the start to keep cleanup away.';

ALTER TABLE ONLY public.media_uploads
    ADD CONSTRAINT media_uploads_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.media_uploads
    ADD CONSTRAINT media_uploads_source_object_key_key UNIQUE (source_object_key);

CREATE INDEX media_uploads_draft_idx ON public.media_uploads USING btree (draft_id, created_at);

CREATE UNIQUE INDEX media_uploads_original_key ON public.media_uploads USING btree (attachment_id) WHERE (draft_id IS NULL);

CREATE INDEX media_uploads_raw_cleanup_idx ON public.media_uploads USING btree (created_at) WHERE (raw_deleted_at IS NULL);

ALTER TABLE ONLY public.media_uploads
    ADD CONSTRAINT media_uploads_attachment_id_fkey FOREIGN KEY (attachment_id, source_sha256) REFERENCES public.attachments(id, sha256);

