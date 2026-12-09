CREATE TRIGGER accounts_redact_build_history
    AFTER UPDATE OF deleted_at ON public.accounts
    FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL)
    EXECUTE FUNCTION public.redact_deleted_account_build_history();
