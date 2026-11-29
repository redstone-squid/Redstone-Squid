CREATE OR REPLACE VIEW build_retained_image_previews AS
 SELECT DISTINCT ON (b.id) b.id AS build_id,
    a.upload_id,
    a.width,
    a.height
   FROM builds b
     JOIN submission_finalization_results f ON f.build_id = b.id
     JOIN submission_receipt_media r ON r.job_id = f.job_id
     JOIN media_uploads u ON u.id = r.upload_id AND u.draft_id = b.source_submission_draft_id
     JOIN media_artifacts a ON a.upload_id = u.id
     JOIN media_artifact_objects o ON o.object_key = a.object_key
  WHERE b.submission_status = 1 AND a.role = 'output'::text AND o.deleted_at IS NULL AND (a.content_type = ANY (ARRAY['image/png'::text, 'image/apng'::text, 'image/jpeg'::text, 'image/gif'::text, 'image/webp'::text]))
  ORDER BY b.id, a.id;
