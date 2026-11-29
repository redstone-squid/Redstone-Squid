"""Store translated catalogue labels on tag identities."""

import sqlalchemy as sa
from alembic import op

revision = "e62f410ab781"
down_revision = "c3ed8d6a214f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tag_translations",
        sa.Column("tag_id", sa.BigInteger(), sa.ForeignKey("tag_definitions.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("locale", sa.Text(), primary_key=True),
        sa.Column("label", sa.Text(), nullable=False),
        comment="A tag's display name in one application locale.",
    )
    op.execute("""
CREATE FUNCTION public.refresh_tag_translation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    -- Reuse the tag edit triggers that refresh builds, records, search and Discord.
    UPDATE public.tag_definitions SET updated_at = now()
    WHERE id IN (OLD.tag_id, NEW.tag_id);
    RETURN NULL;
END;
$$;
""")
    op.execute("""
CREATE TRIGGER tag_translations_refresh
AFTER INSERT OR UPDATE OR DELETE ON public.tag_translations
FOR EACH ROW EXECUTE FUNCTION public.refresh_tag_translation();
""")
    op.execute("""
INSERT INTO tag_translations (tag_id, locale, label)
SELECT d.id, 'zh-CN', v.label
FROM tag_definitions d
JOIN (VALUES
    ('always_on_lamp', '常亮灯'),
    ('asdjke', 'ASDJKE'),
    ('banana', '香蕉形'),
    ('bar', '条形'),
    ('carpet', '地毯'),
    ('cave', '洞穴'),
    ('ceiling_trapdoor', '天花板门'),
    ('center_glass', '中央玻璃'),
    ('checkerboard', '棋盘格'),
    ('circle', '圆形'),
    ('clean', '整洁'),
    ('contained', '内含式'),
    ('contained_honey', '内含蜂蜜块'),
    ('contained_honey_blocks', '内含蜂蜜块'),
    ('contained_slime', '内含黏液块'),
    ('contained_slime_blocks', '内含黏液块'),
    ('corner', '转角'),
    ('deluxe', '豪华'),
    ('dentless', '无凹陷'),
    ('diamond', '菱形'),
    ('directional', '有方向性'),
    ('directional_with_fixes', '可修正方向性'),
    ('door_unspecified', '门*'),
    ('downward', '向下'),
    ('dual', '双重'),
    ('dual_cave_corner', '双洞穴转角'),
    ('dual_funnel', '双漏斗形'),
    ('dual_rail', '双铁轨'),
    ('expandable', '可扩展'),
    ('finitely_expandable', '有限可扩展'),
    ('floor_trapdoor', '地板门'),
    ('flush', '平墙'),
    ('flush_layout', '平墙布局'),
    ('full_ceiling_hipster', '全天花板隐藏式'),
    ('full_checkerboard', '全棋盘格'),
    ('full_deluxe', '全豪华'),
    ('full_floor_hipster', '全地面隐藏式'),
    ('full_flush', '完全平墙'),
    ('full_lamp', '全灯'),
    ('full_seamless', '完全无缝'),
    ('full_stargate', '全星际之门'),
    ('full_symmetrical', '完全对称'),
    ('full_sync', '完全同步'),
    ('full_tileable', '完全可拼接'),
    ('full_tnt', '全TNT'),
    ('full_trapdoor', '全活板门式'),
    ('full_wall_hipster', '全墙面隐藏式'),
    ('funnel', '漏斗形'),
    ('glass', '玻璃'),
    ('glass_stripe', '玻璃条纹'),
    ('gold_play_button', '金色播放按钮'),
    ('hidden_lamp', '隐藏灯'),
    ('hidden_sand', '隐藏沙'),
    ('hipster', '隐藏式'),
    ('horizontal', '水平'),
    ('infinitely_expandable', '无限可扩展'),
    ('inverted', '倒置'),
    ('inverted_funnel', '倒漏斗形'),
    ('iris', '虹膜'),
    ('lamp', '红石灯'),
    ('locational', '有位置性'),
    ('locational_with_fixes', '可修正位置性'),
    ('minor_dents_only', '仅轻微凹陷'),
    ('no_clocks', '无时钟'),
    ('no_entities', '无实体'),
    ('no_flying_machines', '无飞行器'),
    ('no_gravity_blocks', '无重力方块'),
    ('no_honey', '无蜂蜜块'),
    ('no_honey_blocks', '无蜂蜜块'),
    ('no_note_blocks', '无音符盒'),
    ('no_observers', '无侦测器'),
    ('no_slime', '无黏液块'),
    ('no_slime_blocks', '无黏液块'),
    ('no_sticky_pistons', '无黏性活塞'),
    ('not_directional', '无方向性'),
    ('not_locational', '无位置性'),
    ('observerless', '无侦测器'),
    ('onion', '洋葱'),
    ('only_wiring_gravity_blocks', '仅布线用重力方块'),
    ('only_wiring_honey', '仅布线用蜂蜜块'),
    ('only_wiring_honey_blocks', '仅布线用蜂蜜块'),
    ('only_wiring_slime', '仅布线用黏液块'),
    ('only_wiring_slime_blocks', '仅布线用黏液块'),
    ('pitch', '斜面'),
    ('quart_seamless', '四分之一无缝'),
    ('rail', '铁轨'),
    ('redstone_block_center', '红石块中心'),
    ('redstone_block_only', '仅红石块'),
    ('regular', '普通'),
    ('reversed', '反向'),
    ('reversed_pitch', '反向斜面'),
    ('right_triangle', '直角三角形'),
    ('sand', '沙子'),
    ('scissor', '剪刀式'),
    ('seamless', '无缝'),
    ('semi_ceiling_hipster', '半天花板隐藏式'),
    ('semi_deluxe', '半豪华'),
    ('semi_floor_hipster', '半地面隐藏式'),
    ('semi_flush', '半平墙'),
    ('semi_seamless', '半无缝'),
    ('semi_sync', '半同步'),
    ('semi_tileable', '半可拼接'),
    ('semi_tnt', '半TNT'),
    ('semi_wall_hipster', '半墙面隐藏式'),
    ('shutter', '百叶窗'),
    ('sissy_bar', '横杆'),
    ('skydoor', '天窗门'),
    ('slab_shifted', '半砖错位'),
    ('slimeful', '使用黏液块'),
    ('slimeless', '无黏液块'),
    ('spiral', '螺旋'),
    ('staircase', '楼梯'),
    ('stargate', '星际之门'),
    ('super_seamless', '超级无缝'),
    ('super_sync', '超级同步'),
    ('symmetrical', '对称'),
    ('tileable', '可拼接'),
    ('torch_and_dust_only', '仅红石火把与红石粉'),
    ('trapdoor', '地板门'),
    ('triangle', '三角形'),
    ('unknown_direction', '方向未知'),
    ('up_to_date', '适用当前版本'),
    ('upward', '向上'),
    ('variable', '可变尺寸'),
    ('vault', '金库'),
    ('vertical', '竖向'),
    ('vertical_bar', '竖条'),
    ('vertical_glass_stripe', '竖向玻璃条纹'),
    ('vertical_pitch', '竖向斜面'),
    ('vortex', '旋涡'),
    ('wall_trapdoor', '墙面活板门'),
    ('weatherproof', '全天候'),
    ('windows', '窗格'),
    ('yaw', '偏航'),
    ('zomba', 'Zomba'),
    ('zombi', 'Zombi')
) AS v(stable_key, label) ON d.stable_key = v.stable_key
ON CONFLICT (tag_id, locale) DO NOTHING;
""")


def downgrade() -> None:
    op.drop_table("tag_translations")
    op.execute("DROP FUNCTION public.refresh_tag_translation()")
