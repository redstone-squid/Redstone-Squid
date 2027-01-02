CREATE SEQUENCE public.credited_names_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.credited_names_id_seq OWNED BY public.credited_names.id;

