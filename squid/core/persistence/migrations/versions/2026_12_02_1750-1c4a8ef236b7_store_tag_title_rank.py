"""Store catalogue title precedence on tag definitions."""

from alembic import op

revision = "1c4a8ef236b7"
down_revision = "a75f93db24c1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tag_definitions RENAME COLUMN default_display_order TO title_rank")
    op.execute("ALTER TABLE tag_definitions ALTER COLUMN title_rank DROP NOT NULL")
    op.execute(
        "ALTER TABLE tag_definitions RENAME CONSTRAINT tag_definitions_display_order_check TO tag_definitions_title_rank_check"
    )
    # Older imports used generated stable keys. Match the former grammar by section and name.
    op.execute("""
        UPDATE tag_definitions AS tag SET title_rank = (
            SELECT rank FROM (VALUES
                ('wiring-placement', 'super seamless', 1),
                ('wiring-placement', 'full seamless', 2),
                ('wiring-placement', 'semi seamless', 3),
                ('wiring-placement', 'quart seamless', 4),
                ('wiring-placement', 'seamless', 5),
                ('wiring-placement', 'dentless', 6),
                ('wiring-placement', 'minor dents only', 7),
                ('wiring-placement', 'full trapdoor', 8),
                ('wiring-placement', 'trapdoor', 9),
                ('wiring-placement', 'full flush', 10),
                ('wiring-placement', 'semi flush', 11),
                ('wiring-placement', 'flush', 12),
                ('wiring-placement', 'full deluxe', 13),
                ('wiring-placement', 'semi deluxe', 14),
                ('wiring-placement', 'deluxe', 15),
                ('wiring-placement', 'full floor hipster', 16),
                ('wiring-placement', 'full ceiling hipster', 17),
                ('wiring-placement', 'full wall hipster', 18),
                ('wiring-placement', 'semi floor hipster', 19),
                ('wiring-placement', 'semi ceiling hipster', 20),
                ('wiring-placement', 'semi wall hipster', 21),
                ('wiring-placement', 'hipster', 22),
                ('wiring-placement', 'infinitely expandable', 23),
                ('wiring-placement', 'finitely expandable', 24),
                ('wiring-placement', 'expandable', 25),
                ('wiring-placement', 'full tileable', 26),
                ('wiring-placement', 'semi tileable', 27),
                ('wiring-placement', 'tileable', 28),
                ('wiring-placement', 'weatherproof', 29),
                ('animated', 'full symmetrical', 1),
                ('animated', 'symmetrical', 2),
                ('animated', 'super sync', 3),
                ('animated', 'full sync', 4),
                ('animated', 'semi sync', 5),
                ('animated', 'clean', 6),
                ('animated', 'spiral', 7),
                ('animated', 'shutter', 8),
                ('animated', 'scissor', 9),
                ('pattern', 'regular', 1),
                ('pattern', 'iris', 2),
                ('pattern', 'onion', 3),
                ('pattern', 'stargate', 4),
                ('pattern', 'full stargate', 5),
                ('pattern', 'full lamp', 6),
                ('pattern', 'lamp', 7),
                ('pattern', 'sissy bar', 8),
                ('pattern', 'checkerboard', 9),
                ('pattern', 'full checkerboard', 10),
                ('pattern', 'windows', 11),
                ('pattern', 'redstone block center', 12),
                ('pattern', 'sand', 13),
                ('pattern', 'glass', 14),
                ('pattern', 'glass stripe', 15),
                ('pattern', 'center glass', 16),
                ('pattern', 'always on lamp', 17),
                ('pattern', 'funnel', 18),
                ('pattern', 'asdjke', 19),
                ('pattern', 'cave', 20),
                ('pattern', 'corner', 21),
                ('pattern', 'dual cave corner', 22),
                ('pattern', 'staircase', 23),
                ('pattern', 'gold play button', 24),
                ('pattern', 'vortex', 25),
                ('pattern', 'pitch', 26),
                ('pattern', 'bar', 27),
                ('pattern', 'vertical bar', 28),
                ('pattern', 'vertical glass stripe', 29),
                ('pattern', 'vertical pitch', 30),
                ('pattern', 'reversed pitch', 31),
                ('pattern', 'inverted funnel', 32),
                ('pattern', 'dual funnel', 33),
                ('pattern', 'vault', 34),
                ('pattern', 'circle', 35),
                ('pattern', 'triangle', 36),
                ('pattern', 'right triangle', 37),
                ('pattern', 'banana', 38),
                ('pattern', 'diamond', 39),
                ('pattern', 'rail', 40),
                ('pattern', 'dual rail', 41),
                ('pattern', 'carpet', 42),
                ('pattern', 'semi tnt', 43),
                ('pattern', 'full tnt', 44),
                ('pattern', 'hidden lamp', 45),
                ('pattern', 'hidden sand', 46),
                ('component', 'slimeless', 1),
                ('component', 'no slime', 2),
                ('component', 'no honey', 3),
                ('component', 'no gravity blocks', 4),
                ('component', 'no sticky pistons', 5),
                ('component', 'contained slime', 6),
                ('component', 'contained honey', 7),
                ('component', 'only wiring slime', 8),
                ('component', 'only wiring honey', 9),
                ('component', 'only wiring gravity blocks', 10),
                ('component', 'no observers', 11),
                ('component', 'observerless', 12),
                ('component', 'no note blocks', 13),
                ('component', 'no clocks', 14),
                ('component', 'no entities', 15),
                ('component', 'no flying machines', 16),
                ('component', 'contained', 17),
                ('component', 'zomba', 18),
                ('component', 'zombi', 19),
                ('component', 'torch and dust only', 20),
                ('component', 'redstone block only', 21),
                ('component', 'no slime blocks', 2),
                ('component', 'no honey blocks', 3),
                ('component', 'contained slime blocks', 6),
                ('component', 'contained honey blocks', 7),
                ('component', 'only wiring slime blocks', 8),
                ('component', 'only wiring honey blocks', 9),
                ('miscellaneous', 'not locational', 1),
                ('miscellaneous', 'locational with fixes', 2),
                ('miscellaneous', 'directional', 3),
                ('miscellaneous', 'directional with fixes', 4),
                ('miscellaneous', 'up to date', 5)
            ) AS rule(section, term, rank)
            WHERE rule.section = coalesce(tag.restriction_type, tag.semantic_kind)
              AND rule.term = replace(tag.normalized_name, '-', ' ')
        )
    """)
    # Unassigned legacy terms also change to alphabetical order.
    op.execute("SELECT public.upsert_search_projection_request('build', id::text, 'upsert') FROM builds")


def downgrade() -> None:
    op.execute("UPDATE tag_definitions SET title_rank = coalesce(title_rank, 0)")
    op.execute("ALTER TABLE tag_definitions ALTER COLUMN title_rank SET NOT NULL")
    op.execute(
        "ALTER TABLE tag_definitions RENAME CONSTRAINT tag_definitions_title_rank_check TO tag_definitions_display_order_check"
    )
    op.execute("ALTER TABLE tag_definitions RENAME COLUMN title_rank TO default_display_order")
    op.execute("SELECT public.upsert_search_projection_request('build', id::text, 'upsert') FROM builds")
