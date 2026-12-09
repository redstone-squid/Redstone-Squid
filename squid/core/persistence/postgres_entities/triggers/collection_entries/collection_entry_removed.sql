CREATE TRIGGER collection_entry_removed
    AFTER DELETE ON public.collection_entries
    FOR EACH ROW EXECUTE FUNCTION public.bump_collection_membership_revision();
