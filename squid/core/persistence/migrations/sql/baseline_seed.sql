-- Rows a new database starts with. Official tags come from `squid.core.tags.infrastructure.official`.

INSERT INTO public.domain_event_consumers (name) VALUES ('discord'), ('core'), ('build_embeddings');

INSERT INTO public.permission_epoch (id) VALUES (1);

INSERT INTO public.permission_roles (slug, name, description, builtin_key, rank, protected) VALUES
    ('owner', 'Owner', 'The bot owner. Holds everything, unconditionally.', 'owner', 1000, true),
    ('global-admin', 'Global administrator', 'Application-wide moderation, short of destructive and permission-granting powers.', 'global-admin', 800, true),
    ('guild-admin', 'Server administrator', 'What Discord''s Manage Server permission implies, as permission nodes.', 'guild-admin', 500, true),
    ('trusted', 'Trusted', 'The legacy Trusted tier: schematic diagnostics and weighted votes.', 'trusted', 200, true);

INSERT INTO public.rules_revisions (rules_source_digest, ranking_version, title_format_version, activated_at)
VALUES ('312af53ee50a0cb0cee37673a763a6072321039777451997acc23cb26a6ba9ac', '1', '2', now());

-- Before the record rows: with none to recompute, this queues nothing.
INSERT INTO public.tag_units (key, dimension, symbol, aliases, scale_to_base) VALUES
    ('block', 'length', 'blocks', '{block,blocks,b}', 1),
    ('game_tick', 'time', 'gt', '{gt,gametick,gameticks}', 1),
    ('second', 'time', 's', '{s,sec,second,seconds}', 20);

INSERT INTO public.record_input_generations (build_kind)
VALUES ('door'), ('extender'), ('entrance'), ('utility');

INSERT INTO public.record_listing_revisions (source, revision)
SELECT source, gen_random_uuid()
FROM unnest(ARRAY['record_timeline_current', 'versions', 'record_categories', 'record_version_aliases']) AS source;

INSERT INTO public.record_recompute_queue (scope_key, build_kind, reasons, target)
VALUES ('door', 'door', '["incremental_records"]', 'kind'), ('extender', 'extender', '["incremental_records"]', 'kind');

INSERT INTO public.record_version_aliases (edition, name) VALUES ('Java', 'up_to_date'), ('Bedrock', 'up_to_date');

-- Nobody edited these, so they need no edit scope.
ALTER TABLE public.versions DISABLE TRIGGER versions_capture_edit;
INSERT INTO public.versions (edition, label, release_kind, sort_order, released_at) VALUES
    ('Java', 'Beta 1.8.1', 'beta', 0, '2011-09-15T00:00:00Z'),
    ('Java', 'Beta 1.8', 'beta', -1024, '2011-09-14T00:00:00Z'),
    ('Java', 'Beta 1.7.3', 'beta', -2048, '2011-07-08T00:00:00Z'),
    ('Java', 'Beta 1.7.2', 'beta', -3072, '2011-07-01T00:00:00Z'),
    ('Java', 'Beta 1.7_01', 'beta', -4096, '2011-06-30T00:00:00Z'),
    ('Java', 'Beta 1.7', 'beta', -5120, '2011-06-30T00:00:00Z'),
    ('Java', 'Beta 1.6.6', 'beta', -6144, '2011-05-31T00:00:00Z'),
    ('Java', 'Beta 1.6.5', 'beta', -7168, '2011-05-28T00:00:00Z'),
    ('Java', 'Beta 1.6.4', 'beta', -8192, '2011-05-26T00:00:00Z'),
    ('Java', 'Beta 1.6.3', 'beta', -9216, '2011-05-26T00:00:00Z'),
    ('Java', 'Beta 1.6.2', 'beta', -10240, '2011-05-26T00:00:00Z'),
    ('Java', 'Beta 1.6.1', 'beta', -11264, '2011-05-26T00:00:00Z'),
    ('Java', 'Beta 1.6', 'beta', -12288, '2011-05-26T00:00:00Z'),
    ('Java', 'Beta 1.5_02', 'beta', -13312, '2011-04-20T00:00:00Z'),
    ('Java', 'Beta 1.5_01', 'beta', -14336, '2011-04-20T00:00:00Z'),
    ('Java', 'Beta 1.5', 'beta', -15360, '2011-04-19T00:00:00Z'),
    ('Java', 'Beta 1.4_01', 'beta', -16384, '2011-04-05T00:00:00Z'),
    ('Java', 'Beta 1.4', 'beta', -17408, '2011-03-31T00:00:00Z'),
    ('Java', 'Beta 1.3_01', 'beta', -18432, '2011-02-23T00:00:00Z'),
    ('Java', 'Beta 1.3', 'beta', -19456, '2011-02-22T00:00:00Z'),
    ('Java', 'Beta 1.2_02', 'beta', -20480, '2011-01-21T00:00:00Z'),
    ('Java', 'Beta 1.2_01', 'beta', -21504, '2011-01-14T00:00:00Z'),
    ('Java', 'Beta 1.2', 'beta', -22528, '2011-01-13T00:00:00Z'),
    ('Java', 'Beta 1.1_02', 'beta', -23552, '2010-12-22T00:00:00Z'),
    ('Java', 'Beta 1.1_01', 'beta', -24576, '2010-12-22T00:00:00Z'),
    ('Java', 'Beta 1.1', 'beta', -25600, '2010-12-22T00:00:00Z'),
    ('Java', 'Beta 1.0.2', 'beta', -26624, '2010-12-21T00:00:00Z'),
    ('Java', 'Beta 1.0_01', 'beta', -27648, '2010-12-20T00:00:00Z'),
    ('Java', 'Beta 1.0', 'beta', -28672, '2010-12-20T00:00:00Z');
ALTER TABLE public.versions ENABLE TRIGGER versions_capture_edit;
