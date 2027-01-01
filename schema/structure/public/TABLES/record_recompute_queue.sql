CREATE TABLE public.record_recompute_queue (
    id bigint NOT NULL,
    scope_key text NOT NULL,
    build_kind text NOT NULL,
    build_id bigint,
    reasons jsonb DEFAULT '[]'::jsonb NOT NULL,
    enqueued_at timestamp with time zone DEFAULT now() NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    claimed_at timestamp with time zone,
    last_error text,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    claim_token uuid,
    target text DEFAULT 'kind'::text NOT NULL,
    record_id bigint,
    CONSTRAINT record_recompute_queue_attempts_nonnegative CHECK ((attempts >= 0)),
    CONSTRAINT record_recompute_queue_build_kind_check CHECK ((build_kind = ANY (ARRAY['door'::text, 'extender'::text, 'entrance'::text, 'utility'::text, 'flying_machine'::text]))),
    CONSTRAINT record_recompute_queue_claim_complete CHECK (((claimed_at IS NULL) = (claim_token IS NULL))),
    CONSTRAINT record_recompute_queue_target_check CHECK (((target = ANY (ARRAY['kind'::text, 'audit'::text, 'build'::text, 'record'::text])) AND ((build_id IS NOT NULL) = (target = 'build'::text)) AND ((record_id IS NOT NULL) = (target = 'record'::text))))
);

COMMENT ON TABLE public.record_recompute_queue IS 'A durable request to recompute what one change affects.

`scope_key` deduplicates requests: the kind alone for a whole-kind
recompute, otherwise the kind and target, such as `door:build:12`.';

COMMENT ON COLUMN public.record_recompute_queue.available_at IS 'Earliest next claim time; retry backoff advances it without changing the enqueue time.';

COMMENT ON COLUMN public.record_recompute_queue.claim_token IS 'Token identifying the current claim, cleared when new work replaces it.

Completion and failure updates match this token to preserve work enqueued
or reclaimed after the worker started.';

ALTER TABLE ONLY public.record_recompute_queue
    ADD CONSTRAINT record_recompute_queue_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.record_recompute_queue
    ADD CONSTRAINT record_recompute_queue_scope_key_key UNIQUE (scope_key);

CREATE INDEX record_recompute_queue_build_idx ON public.record_recompute_queue USING btree (build_id);

CREATE INDEX record_recompute_queue_kind_idx ON public.record_recompute_queue USING btree (build_kind);

CREATE INDEX record_recompute_queue_ready_idx ON public.record_recompute_queue USING btree (available_at) WHERE (claimed_at IS NULL);

CREATE INDEX record_recompute_queue_record_idx ON public.record_recompute_queue USING btree (record_id);

CREATE TRIGGER record_recompute_queue_advance_generation AFTER INSERT OR UPDATE OF enqueued_at ON public.record_recompute_queue FOR EACH ROW EXECUTE FUNCTION public.advance_record_input_generation();

CREATE TRIGGER record_recompute_queue_work_activity AFTER INSERT OR DELETE OR UPDATE ON public.record_recompute_queue FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', 'id');

ALTER TABLE ONLY public.record_recompute_queue
    ADD CONSTRAINT record_recompute_queue_record_id_fkey FOREIGN KEY (record_id) REFERENCES public.records(id) ON DELETE CASCADE;

