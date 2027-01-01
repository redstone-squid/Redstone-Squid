CREATE TRIGGER flying_machine_modes_enqueue_build_change
    AFTER INSERT OR DELETE OR UPDATE ON public.flying_machine_modes
    FOR EACH ROW
    EXECUTE FUNCTION public.enqueue_build_change();
