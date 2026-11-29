CREATE TABLE public.retained_image_previews (
    artifact_id bigint NOT NULL,
    attempts integer NOT NULL,
    retry_at timestamp with time zone NOT NULL,
    square_content bytea,
    medium_content bytea
);

COMMENT ON TABLE public.retained_image_previews IS 'Bounded WebP previews and retry state for a retained image output.';

ALTER TABLE ONLY public.retained_image_previews
    ADD CONSTRAINT retained_image_previews_pkey PRIMARY KEY (artifact_id);

ALTER TABLE ONLY public.retained_image_previews
    ADD CONSTRAINT retained_image_previews_artifact_id_fkey FOREIGN KEY (artifact_id) REFERENCES public.media_artifacts(id) ON DELETE CASCADE;

