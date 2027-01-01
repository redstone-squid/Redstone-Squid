"""Fluent labels for title words that are not declared official tags.

Declared tags translate through `squid.core.tags.official`. What remains here are grammar words,
such as orientations, and the names of production tags that are not declared yet; remove those
once they are.
"""

from squid.core.i18n import tr

TITLE_TERMS = {
    "edition": {
        "bedrock": tr(t"catalogue-term-bedrock = Bedrock"),
    },
    "type": {
        "full checkerboard": tr(t"catalogue-term-full-checkerboard = Full Checkerboard"),
        "full stargate": tr(t"catalogue-term-full-stargate = Full Stargate"),
        "glass": tr(t"catalogue-term-glass = Glass"),
        "hidden sand": tr(t"catalogue-term-hidden-sand = Hidden Sand"),
        "inverted funnel": tr(t"catalogue-term-inverted-funnel = Inverted Funnel"),
        "reversed pitch": tr(t"catalogue-term-reversed-pitch = Reversed Pitch"),
        "vertical bar": tr(t"catalogue-term-vertical-bar = Vertical Bar"),
        "vertical glass stripe": tr(t"catalogue-term-vertical-glass-stripe = Vertical Glass Stripe"),
        "vertical pitch": tr(t"catalogue-term-vertical-pitch = Vertical Pitch"),
    },
    "size": {
        "variable": tr(t"catalogue-term-variable = Variable"),
    },
    "orientation": {
        "2 way diagonal": tr(t"catalogue-term-2-way-diagonal = 2-way Diagonal"),
        "2 way horizontal": tr(t"catalogue-term-2-way-horizontal = 2-way Horizontal"),
        "2 way vertical": tr(t"catalogue-term-2-way-vertical = 2-way Vertical"),
        "4 way horizontal": tr(t"catalogue-term-4-way-horizontal = 4-way Horizontal"),
        "diagonal": tr(t"catalogue-term-diagonal = Diagonal"),
        "downward": tr(t"catalogue-term-downward = Downward"),
        "horizontal": tr(t"catalogue-term-horizontal = Horizontal"),
        "hipster": tr(t"catalogue-term-hipster = Hipster"),
        "semi hipster": tr(t"catalogue-term-semi-hipster = Semi Hipster"),
        "skydoor": tr(t"catalogue-term-skydoor = Skydoor"),
        "trapdoor": tr(t"catalogue-term-trapdoor = Trapdoor"),
        "unknown direction": tr(t"catalogue-term-unknown-direction = Unknown Direction"),
        "upward": tr(t"catalogue-term-upward = Upward"),
    },
    "wiring": {
        "full deluxe": tr(t"catalogue-term-full-deluxe = Full Deluxe"),
        "weatherproof": tr(t"catalogue-term-weatherproof = Weatherproof"),
    },
    "animated": {
        "clean": tr(t"catalogue-term-clean = Clean"),
        "full symmetrical": tr(t"catalogue-term-full-symmetrical = Full Symmetrical"),
        "full sync": tr(t"catalogue-term-full-sync = Full Sync"),
        "scissor": tr(t"catalogue-term-scissor = Scissor"),
        "semi sync": tr(t"catalogue-term-semi-sync = Semi Sync"),
        "shutter": tr(t"catalogue-term-shutter = Shutter"),
        "spiral": tr(t"catalogue-term-spiral = Spiral"),
        "super sync": tr(t"catalogue-term-super-sync = Super Sync"),
        "symmetrical": tr(t"catalogue-term-symmetrical = Symmetrical"),
    },
    "component": {
        "contained": tr(t"catalogue-term-contained = Contained"),
        "contained honey": tr(t"catalogue-term-contained-honey = Contained Honey"),
        "contained slime": tr(t"catalogue-term-contained-slime = Contained Slime"),
        "no honey": tr(t"catalogue-term-no-honey = No Honey"),
        "only wiring honey": tr(t"catalogue-term-only-wiring-honey = Only Wiring Honey"),
        "only wiring slime": tr(t"catalogue-term-only-wiring-slime = Only Wiring Slime"),
    },
    "miscellaneous": {
        "up to date": tr(t"catalogue-term-up-to-date = Up To Date"),
    },
}
