__version__ = "0.2.0"
version_split = __version__.split(".")
__spec_version__ = (
    (1000 * int(version_split[0]))
    + (10 * int(version_split[1]))
    + (1 * int(version_split[2]))
)

# Keep package import side-effect free. Validator imports initialize disk-backed
# caches, which should happen only when validator functionality is requested—not
# during version checks, packaging, CLI discovery, or legacy service startup.
import importlib

__all__ = ["api", "base", "protocol", "validator"]


def __getattr__(name):
    if name in __all__:
        module = importlib.import_module(f".{name}", __name__)
        globals()[name] = module
        return module
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
