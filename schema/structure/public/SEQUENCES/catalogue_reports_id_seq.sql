CREATE SEQUENCE public.catalogue_reports_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.catalogue_reports_id_seq OWNED BY public.catalogue_reports.id;

