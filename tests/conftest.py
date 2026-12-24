"""Global configuration that is intentionally free of application fixtures."""

import os
from pathlib import Path

from hypothesis import HealthCheck, settings

import squid.config

# Tests set the settings they need. A developer's shell or checkout .env must not fill in the rest.
for _name in [name for name in os.environ if name.upper().startswith("SQUID_")]:
    del os.environ[_name]
squid.config.DEFAULT_DOTENV_PATH = Path(os.devnull)

# Hypothesis measures generation and examples in wall time, so other processes can fail a sound property.
settings.register_profile("local", deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.register_profile("ci", settings.get_profile("local"), max_examples=500, print_blob=True)
settings.load_profile(os.getenv("HYPOTHESIS_PROFILE", "local"))
