"""Global configuration that is intentionally free of application fixtures."""

import os
from pathlib import Path

from hypothesis import settings

import squid.config

# Tests set the settings they need. A developer's shell or checkout .env must not fill in the rest.
for _name in [name for name in os.environ if name.upper().startswith("SQUID_")]:
    del os.environ[_name]
squid.config.DEFAULT_DOTENV_PATH = Path(os.devnull)

settings.register_profile(
    "ci",
    max_examples=500,
    deadline=None,
    print_blob=True,
)
settings.load_profile(os.getenv("HYPOTHESIS_PROFILE", "default"))
