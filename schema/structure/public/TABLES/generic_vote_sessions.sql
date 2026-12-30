CREATE TABLE public.generic_vote_sessions (
    vote_session_id bigint NOT NULL,
    guild_id bigint,
    question text NOT NULL,
    visibility text NOT NULL,
    deadline timestamp with time zone NOT NULL,
    scope text DEFAULT 'guild'::text NOT NULL,
    voting_ended_at timestamp with time zone,
    retry_at timestamp with time zone,
    count_revision integer DEFAULT 0 NOT NULL,
    count_attempts integer DEFAULT 0 NOT NULL,
    unreadable_cards jsonb DEFAULT '[]'::jsonb NOT NULL,
    review_history jsonb DEFAULT '[]'::jsonb NOT NULL,
    publication_channel_id bigint,
    publication_guild_id bigint,
    multiple_choice boolean DEFAULT false NOT NULL,
    edited_at timestamp with time zone,
    description text DEFAULT ''::text NOT NULL,
    winner_count integer DEFAULT 1 NOT NULL,
    announce_in_channels boolean DEFAULT true NOT NULL,
    announcement_channel_id bigint,
    announce_to_author boolean DEFAULT false NOT NULL,
    CONSTRAINT generic_vote_sessions_network_guild_check CHECK (((scope = 'guild'::text) OR (guild_id IS NULL))),
    CONSTRAINT generic_vote_sessions_publication_destination_check CHECK (((publication_channel_id IS NULL) = (publication_guild_id IS NULL))),
    CONSTRAINT generic_vote_sessions_scope_check CHECK ((scope = ANY (ARRAY['guild'::text, 'network'::text]))),
    CONSTRAINT generic_vote_sessions_visibility_check CHECK ((visibility = ANY (ARRAY['anonymous_live'::text, 'visible_live'::text, 'anonymous_hidden'::text]))),
    CONSTRAINT generic_vote_sessions_winner_count_check CHECK (((winner_count = 1) OR ((winner_count > 1) AND multiple_choice)))
);

COMMENT ON TABLE public.generic_vote_sessions IS 'Metadata for a user-created generic poll.';

COMMENT ON COLUMN public.generic_vote_sessions.guild_id IS 'The guild a server poll belongs to, whose roles weigh its ballots; network polls have none.';

COMMENT ON COLUMN public.generic_vote_sessions.scope IS 'Whether publication is limited to the owning guild or spans configured vote channels.';

COMMENT ON COLUMN public.generic_vote_sessions.multiple_choice IS 'Whether a voter may select more than one option.';

COMMENT ON COLUMN public.generic_vote_sessions.edited_at IS 'When the question or description last changed after posting. Earlier wordings are in `review_history`.';

COMMENT ON COLUMN public.generic_vote_sessions.description IS 'Markdown shown under the question. Empty when the author wrote none.';

COMMENT ON COLUMN public.generic_vote_sessions.winner_count IS 'How many options win, more if the last place is tied. Only a multiple-choice poll has several.';

COMMENT ON COLUMN public.generic_vote_sessions.announce_in_channels IS 'Whether closing the poll posts its result beside the poll''s cards.';

COMMENT ON COLUMN public.generic_vote_sessions.announcement_channel_id IS 'A channel in the publication guild for the result, instead of the one the poll was posted in.';

COMMENT ON COLUMN public.generic_vote_sessions.announce_to_author IS 'Whether closing the poll sends its result to the author by direct message.';

ALTER TABLE ONLY public.generic_vote_sessions
    ADD CONSTRAINT generic_vote_sessions_pkey PRIMARY KEY (vote_session_id);

CREATE INDEX generic_vote_sessions_deadline_idx ON public.generic_vote_sessions USING btree (deadline);

CREATE INDEX generic_vote_sessions_guild_idx ON public.generic_vote_sessions USING btree (guild_id);

CREATE CONSTRAINT TRIGGER generic_vote_sessions_kind_subtype_check AFTER INSERT OR DELETE OR UPDATE ON public.generic_vote_sessions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_vote_session_kind_subtype();

ALTER TABLE ONLY public.generic_vote_sessions
    ADD CONSTRAINT generic_vote_sessions_guild_id_fkey FOREIGN KEY (guild_id) REFERENCES public.server_settings(server_id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.generic_vote_sessions
    ADD CONSTRAINT generic_vote_sessions_vote_session_id_fkey FOREIGN KEY (vote_session_id) REFERENCES public.vote_sessions(id) ON UPDATE CASCADE ON DELETE CASCADE;

