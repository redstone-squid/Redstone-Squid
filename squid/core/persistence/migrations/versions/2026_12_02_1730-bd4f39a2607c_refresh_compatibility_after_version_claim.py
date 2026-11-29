"""Keep effective compatibility current when declared build versions are written directly."""

from alembic import op

revision = "bd4f39a2607c"
down_revision = "7e51bc4f2d63"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE FUNCTION public.refresh_compatibility_after_version_claim() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'DELETE' OR (TG_OP = 'UPDATE' AND OLD.build_id <> NEW.build_id) THEN
        PERFORM public.refresh_build_compatibility(OLD.build_id);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        PERFORM public.refresh_build_compatibility(NEW.build_id);
    END IF;
    RETURN NULL;
END;
    $$;
""")
    op.execute("""
CREATE TRIGGER build_versions_compatibility_refresh
    AFTER INSERT OR DELETE OR UPDATE ON public.build_versions
    FOR EACH ROW
    EXECUTE FUNCTION public.refresh_compatibility_after_version_claim();
""")


def downgrade() -> None:
    op.execute("DROP TRIGGER build_versions_compatibility_refresh ON public.build_versions")
    op.execute("DROP FUNCTION public.refresh_compatibility_after_version_claim()")
