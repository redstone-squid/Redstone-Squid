"""Measure and validate completed classic messages."""

from squid_ui.content.assets import Asset
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.limits import ClassicLimits, DiscordAxis
from squid_ui.ext.discord.planning.composition.constraints import validate_control
from squid_ui.planning.composition import (
    Evaluation,
    PlanningContext,
)
from squid_ui.planning.resources import ResourceCost
from squid_ui.target_types import Axis


def embed_text_size(embed: scene.Embed) -> int:
    return (
        len(embed.title or "")
        + len(embed.description or "")
        + sum(len(field.name) + len(field.value) for field in embed.fields)
        + (len(embed.footer.text) if embed.footer else 0)
        + (len(embed.author.name) if embed.author else 0)
    )


def message_cost(body: scene.ClassicMessage) -> ResourceCost:
    return ResourceCost(
        {
            DiscordAxis.CONTENT_TEXT: len(body.content or ""),
            DiscordAxis.EMBED_TEXT: sum(embed_text_size(embed) for embed in body.embeds),
            DiscordAxis.EMBEDS: len(body.embeds),
            Axis.ROWS: len(body.rows),
            Axis.CONTROLS: sum(len(row.controls) for row in body.rows),
        }
    )


def validate_scene(
    limits: ClassicLimits,
    body: scene.ClassicMessage,
    expected: Evaluation[Asset, scene.ClassicMessage],
    context: PlanningContext,
) -> None:
    context.work.consume(1 + len(body.embeds) + sum(1 + len(row.controls) for row in body.rows))
    for row in body.rows:
        for control in row.controls:
            validate_control(control, limits.components)
    actual = message_cost(body) + expected.resources.cost
    if (
        body != expected.preparation
        or actual != expected.cost
        or not actual.within(limits.capacities)
        or any(
            len(embed.description or "") > limits.embeds.description
            or len(embed.title or "") > limits.embeds.title
            or (len(embed.footer.text) if embed.footer else 0) > limits.embeds.footer
            or (len(embed.author.name) if embed.author else 0) > limits.embeds.author
            for embed in body.embeds
        )
        or any(len(embed.fields) > limits.embeds.fields for embed in body.embeds)
        or any(
            not field.name
            or not field.value
            or len(field.name) > limits.embeds.field_name
            or len(field.value) > limits.embeds.field_value
            for embed in body.embeds
            for field in embed.fields
        )
        or any(len(row.controls) > limits.components.row_buttons for row in body.rows)
    ):
        message = "built classic composition disagrees with evaluation"
        raise DrawInvariantError(message)
