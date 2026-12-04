-- Queue the titles whose current standings a statement changed.
CREATE FUNCTION public.enqueue_timeline_search() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM public.enqueue_title_search(ARRAY(SELECT DISTINCT title_id FROM new_rows));
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM public.enqueue_title_search(ARRAY(SELECT DISTINCT title_id FROM old_rows));
    ELSE
        PERFORM public.enqueue_title_search(ARRAY(SELECT title_id FROM new_rows UNION SELECT title_id FROM old_rows));
    END IF;
    RETURN NULL;
END;
$$;
