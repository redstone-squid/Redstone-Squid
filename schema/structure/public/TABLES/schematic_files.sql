CREATE TABLE public.schematic_files (
    sha256 text NOT NULL,
    byte_size integer NOT NULL,
    source_format text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    object_key text NOT NULL,
    layout jsonb,
    oldest_release text,
    oldest_release_component text,
    failed_analysis text,
    CONSTRAINT schematic_files_object_key_check CHECK ((object_key = ((('schematics/'::text || "left"(sha256, 2)) || '/'::text) || sha256))),
    CONSTRAINT schematic_files_oldest_release_complete CHECK (((oldest_release IS NULL) = (oldest_release_component IS NULL))),
    CONSTRAINT schematic_files_size_bounded CHECK (((byte_size > 0) AND (byte_size <= 16777216)))
);

COMMENT ON TABLE public.schematic_files IS 'Relational metadata for a content-addressed schematic artifact.';

COMMENT ON COLUMN public.schematic_files.sha256 IS 'Lowercase hex SHA-256 of the object payload, and the identity of this row.';

COMMENT ON COLUMN public.schematic_files.byte_size IS 'Object payload size used to bound downloads.';

COMMENT ON COLUMN public.schematic_files.source_format IS 'The format the content sniffer identified, e.g. `litematic`.';

COMMENT ON COLUMN public.schematic_files.layout IS 'Positions of the redstone components by kind and settings. See `ComponentLayout`.

Null until the file is analyzed again. Large builds take megabytes, so select it only when needed.';

COMMENT ON COLUMN public.schematic_files.oldest_release IS 'The first Java release with every component in the file, such as `1.11.0`. See `OldestRelease`.

The build may need a newer one. Null until the file is analyzed again, or if its components are all older
than the version catalogue.';

COMMENT ON COLUMN public.schematic_files.oldest_release_component IS 'A component added in `oldest_release`, such as `observer`.';

COMMENT ON COLUMN public.schematic_files.failed_analysis IS 'The analyzer and schema version, such as `nucleation-0.22.0/6`, that failed to analyze the stored file again.

The worker tries again once either is newer or someone changes the launches.';

ALTER TABLE ONLY public.schematic_files
    ADD CONSTRAINT schematic_files_pkey PRIMARY KEY (sha256);

