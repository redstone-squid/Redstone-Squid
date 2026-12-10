CREATE TABLE public.retained_media_previews (
    artifact_id bigint NOT NULL,
    attempts integer NOT NULL,
    retry_at timestamp with time zone NOT NULL,
    square_content bytea,
    medium_content bytea,
    preview_version smallint DEFAULT '0'::smallint NOT NULL
);

COMMENT ON TABLE public.retained_media_previews IS 'Bounded WebP previews and retry state for a retained output.';

ALTER TABLE ONLY public.retained_media_previews
    ADD CONSTRAINT retained_media_previews_pkey PRIMARY KEY (artifact_id);

ALTER TABLE ONLY public.retained_media_previews
    ADD CONSTRAINT retained_media_previews_artifact_id_fkey FOREIGN KEY (artifact_id) REFERENCES public.media_artifacts(id) ON DELETE CASCADE;

