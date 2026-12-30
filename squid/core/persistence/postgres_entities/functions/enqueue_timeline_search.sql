-- Queue the records whose current results a statement changed.
CREATE FUNCTION public.enqueue_timeline_search() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM public.enqueue_record_search(ARRAY(SELECT DISTINCT record_id FROM new_rows));
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM public.enqueue_record_search(ARRAY(SELECT DISTINCT record_id FROM old_rows));
    ELSE
        PERFORM public.enqueue_record_search(ARRAY(SELECT record_id FROM new_rows UNION SELECT record_id FROM old_rows));
    END IF;
    RETURN NULL;
END;
$$;
