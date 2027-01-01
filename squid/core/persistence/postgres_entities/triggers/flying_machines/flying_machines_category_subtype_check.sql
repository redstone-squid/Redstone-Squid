CREATE CONSTRAINT TRIGGER flying_machines_category_subtype_check
    AFTER INSERT OR DELETE OR UPDATE OF build_id ON public.flying_machines
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    EXECUTE FUNCTION public.enforce_build_category_subtype();
