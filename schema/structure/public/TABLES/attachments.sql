CREATE TABLE public.attachments (
    id uuid NOT NULL,
    filename text NOT NULL,
    content_type text NOT NULL,
    object_key text NOT NULL,
    byte_size bigint NOT NULL,
    sha256 text NOT NULL,
    source_message_id bigint,
    source_attachment_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT attachments_sha256_check CHECK ((sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT attachments_size_positive CHECK ((byte_size > 0))
);

COMMENT ON TABLE public.attachments IS 'An original file shared by every draft or build referencing its source UUID.';

ALTER TABLE ONLY public.attachments
    ADD CONSTRAINT attachments_id_sha256_key UNIQUE (id, sha256);

ALTER TABLE ONLY public.attachments
    ADD CONSTRAINT attachments_object_key_key UNIQUE (object_key);

ALTER TABLE ONLY public.attachments
    ADD CONSTRAINT attachments_pkey PRIMARY KEY (id);

