CREATE TABLE public.record_categories (
    id bigint NOT NULL,
    build_kind text NOT NULL,
    edition text NOT NULL,
    door_size text,
    door_width integer,
    door_height integer,
    door_depth integer,
    extender_length integer,
    orientation text NOT NULL,
    pattern_ids bigint[] NOT NULL,
    pattern_names text[] NOT NULL,
    restriction_ids bigint[] NOT NULL,
    restriction_values jsonb NOT NULL,
    trapdoor boolean DEFAULT false NOT NULL,
    catalogue_order text GENERATED ALWAYS AS ((((lpad(((cardinality(restriction_ids) - (trapdoor)::integer))::text, 10, '0'::text) || lpad(COALESCE((COALESCE(door_width, extender_length))::text, '9999999999'::text), 10, '0'::text)) || lpad(COALESCE((door_height)::text, '9999999999'::text), 10, '0'::text)) || lpad((COALESCE(door_depth, 1))::text, 10, '0'::text))) STORED
);

COMMENT ON TABLE public.record_categories IS 'One record category identity, stored as columns.';

COMMENT ON COLUMN public.record_categories.pattern_names IS 'Legacy extender types stored by name; empty when `pattern_ids` names them.';

COMMENT ON COLUMN public.record_categories.restriction_values IS '`[tag_id, operator, value]` triples, in `CategoryIdentity.restriction_values` order.';

COMMENT ON COLUMN public.record_categories.trapdoor IS 'Whether `restriction_ids` holds the trapdoor restriction, which people see as a door type.';

COMMENT ON COLUMN public.record_categories.catalogue_order IS 'Fewer restrictions besides trapdoor first, then smaller openings or lengths; fixed width for string cursors.';

ALTER TABLE ONLY public.record_categories
    ADD CONSTRAINT record_categories_identity UNIQUE NULLS NOT DISTINCT (build_kind, edition, door_size, extender_length, orientation, pattern_ids, pattern_names, restriction_ids, restriction_values);

ALTER TABLE ONLY public.record_categories
    ADD CONSTRAINT record_categories_pkey PRIMARY KEY (id);

CREATE INDEX record_categories_series_idx ON public.record_categories USING btree (build_kind, edition, orientation, pattern_ids, pattern_names, restriction_ids, restriction_values, id);

CREATE TRIGGER touch_record_listing_revision AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON public.record_categories FOR EACH STATEMENT EXECUTE FUNCTION public.touch_record_listing_revision();

