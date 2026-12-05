"""The voice service of Plasma Assist."""

from importlib.metadata import version

# The package is always installed (also for the tests: `pip install -e`), so its metadata exists.
__version__ = version("plasma-assist")
