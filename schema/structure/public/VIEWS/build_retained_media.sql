CREATE OR REPLACE VIEW build_retained_media AS
 SELECT DISTINCT b.id AS build_id,
    b.submission_status,
    a.id AS artifact_id,
    a.upload_id,
    a.content_type,
    a.width,
    a.height,
    p.medium_content IS NOT NULL AS preview_ready
   FROM builds b
     JOIN submission_finalization_results f ON f.build_id = b.id
     JOIN submission_receipt_media r ON r.job_id = f.job_id
     JOIN media_uploads u ON u.id = r.upload_id AND u.draft_id = b.source_submission_draft_id
     JOIN media_artifacts a ON a.upload_id = u.id
     JOIN media_artifact_objects o ON o.object_key = a.object_key
     LEFT JOIN retained_media_previews p ON p.artifact_id = a.id
  WHERE a.role = 'output'::text AND o.deleted_at IS NULL;
