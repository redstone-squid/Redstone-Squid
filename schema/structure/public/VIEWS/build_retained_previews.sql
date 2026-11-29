CREATE OR REPLACE VIEW build_retained_previews AS
 SELECT DISTINCT ON (build_id) build_id,
    upload_id,
    content_type,
    width,
    height,
    preview_ready
   FROM build_retained_media
  WHERE submission_status = 1 AND ((content_type = ANY (ARRAY['image/png'::text, 'image/apng'::text, 'image/jpeg'::text, 'image/gif'::text, 'image/webp'::text])) OR content_type ~~ 'video/%'::text AND preview_ready)
  ORDER BY build_id, (content_type ~~ 'video/%'::text), artifact_id;
