"""Catalogue names for display fixtures with optional miscellaneous restrictions."""

from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading, FormattedTitle, TitleSection, TitleToken


def catalogue_name(first_line: str, miscellaneous: str | None = None) -> CatalogueName:
    inline = f"{first_line} ({miscellaneous})" if miscellaneous else first_line
    return CatalogueName(FormalHeading(first_line, miscellaneous), inline)


def formatted_title(title: str, subtitle: str | None = None) -> FormattedTitle:
    return FormattedTitle(
        (TitleToken(title, TitleSection.FIXED_NOUN),),
        (TitleToken(subtitle, TitleSection.MISCELLANEOUS),) if subtitle else (),
    )
