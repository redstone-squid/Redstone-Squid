CREATE TRIGGER collection_entry_retargeted
    AFTER UPDATE OF build_id, record_id, creator_id, tag_id ON public.collection_entries
    FOR EACH ROW
    WHEN ((OLD.build_id, OLD.record_id, OLD.creator_id, OLD.tag_id)
        IS DISTINCT FROM (NEW.build_id, NEW.record_id, NEW.creator_id, NEW.tag_id))
    EXECUTE FUNCTION public.bump_collection_membership_revision();
