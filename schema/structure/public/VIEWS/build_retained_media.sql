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
     JOIN LATERAL ( SELECT r.upload_id
           FROM submission_finalization_results f
             JOIN submission_receipt_media r USING (job_id)
             JOIN submission_finalization_jobs j ON j.id = f.job_id
          WHERE f.build_id = b.id AND j.draft_id = b.source_submission_draft_id AND b.retained_media_ids IS NULL
        UNION ALL
         SELECT unnest(b.retained_media_ids) AS upload_id) chosen ON true
     JOIN media_artifacts a ON a.upload_id = chosen.upload_id
     JOIN media_artifact_objects o ON o.object_key = a.object_key
     LEFT JOIN retained_media_previews p ON p.artifact_id = a.id
  WHERE a.role = 'output'::text AND o.deleted_at IS NULL;
