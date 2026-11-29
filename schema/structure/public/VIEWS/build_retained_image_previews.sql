CREATE OR REPLACE VIEW build_retained_image_previews AS
 SELECT DISTINCT ON (build_id) build_id,
    upload_id,
    width,
    height,
    preview_ready
   FROM build_retained_media
  WHERE submission_status = 1 AND (content_type = ANY (ARRAY['image/png'::text, 'image/apng'::text, 'image/jpeg'::text, 'image/gif'::text, 'image/webp'::text]))
  ORDER BY build_id, artifact_id;
