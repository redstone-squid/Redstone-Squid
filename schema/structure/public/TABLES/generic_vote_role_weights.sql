CREATE TABLE public.generic_vote_role_weights (
    vote_session_id bigint NOT NULL,
    role_id bigint NOT NULL,
    multiplier double precision NOT NULL,
    CONSTRAINT generic_vote_role_weights_multiplier_check CHECK (((multiplier > (0)::double precision) AND (multiplier <> 'Infinity'::double precision) AND (multiplier <> 'NaN'::double precision)))
);

COMMENT ON TABLE public.generic_vote_role_weights IS 'A role multiplier one server poll was created with.';

ALTER TABLE ONLY public.generic_vote_role_weights
    ADD CONSTRAINT generic_vote_role_weights_pkey PRIMARY KEY (vote_session_id, role_id);

ALTER TABLE ONLY public.generic_vote_role_weights
    ADD CONSTRAINT generic_vote_role_weights_vote_session_id_fkey FOREIGN KEY (vote_session_id) REFERENCES public.generic_vote_sessions(vote_session_id) ON DELETE CASCADE;

