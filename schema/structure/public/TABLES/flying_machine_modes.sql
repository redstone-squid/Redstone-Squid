CREATE TABLE public.flying_machine_modes (
    id bigint NOT NULL,
    build_id bigint NOT NULL,
    dx integer NOT NULL,
    dy integer NOT NULL,
    dz integer NOT NULL,
    cycle_time numeric NOT NULL,
    push_limit integer,
    pinhole_size integer,
    speed numeric GENERATED ALWAYS AS (((20.0 * (((abs(dx) + abs(dy)) + abs(dz)))::numeric) / cycle_time)) STORED NOT NULL,
    CONSTRAINT flying_machine_modes_cycle_check CHECK (((cycle_time >= (1)::numeric) AND (cycle_time = trunc(cycle_time)))),
    CONSTRAINT flying_machine_modes_facts_positive CHECK (((push_limit >= 1) AND (pinhole_size >= 1))),
    CONSTRAINT flying_machine_modes_moves CHECK (((dx <> 0) OR (dy <> 0) OR (dz <> 0)))
);

COMMENT ON TABLE public.flying_machine_modes IS 'One movement that a flying machine can repeat. Records rank these, so a saved one keeps its ID.';

COMMENT ON COLUMN public.flying_machine_modes.dx IS 'Blocks moved each cycle, along the axes of the schematic.';

COMMENT ON COLUMN public.flying_machine_modes.cycle_time IS 'Game ticks between repeats. Some machines need more than a bigint holds.';

COMMENT ON COLUMN public.flying_machine_modes.push_limit IS 'The most blocks that one piston moves at once.';

COMMENT ON COLUMN public.flying_machine_modes.pinhole_size IS 'How many cells of a wall across its path must be open for the machine to fit through.';

COMMENT ON COLUMN public.flying_machine_modes.speed IS 'Blocks per second, adding the blocks moved along each axis.';

ALTER TABLE ONLY public.flying_machine_modes ALTER COLUMN id SET DEFAULT nextval('public.flying_machine_modes_id_seq'::regclass);

ALTER TABLE ONLY public.flying_machine_modes
    ADD CONSTRAINT flying_machine_modes_movement_key UNIQUE (build_id, dx, dy, dz, cycle_time);

ALTER TABLE ONLY public.flying_machine_modes
    ADD CONSTRAINT flying_machine_modes_pkey PRIMARY KEY (id);

CREATE TRIGGER flying_machine_modes_capture_edit BEFORE INSERT OR DELETE OR UPDATE ON public.flying_machine_modes FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger();

CREATE TRIGGER flying_machine_modes_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.flying_machine_modes FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change();

CREATE TRIGGER flying_machine_modes_reject_truncate BEFORE TRUNCATE ON public.flying_machine_modes FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger();

ALTER TABLE ONLY public.flying_machine_modes
    ADD CONSTRAINT flying_machine_modes_build_id_fkey FOREIGN KEY (build_id) REFERENCES public.flying_machines(build_id) ON DELETE CASCADE;

