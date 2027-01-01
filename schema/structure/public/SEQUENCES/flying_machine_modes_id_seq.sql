CREATE SEQUENCE public.flying_machine_modes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.flying_machine_modes_id_seq OWNED BY public.flying_machine_modes.id;

