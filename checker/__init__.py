"""rcp-ontology：平台本体（TBox）与一致性检查器。"""

from ._version import __version__
from .loader import Finding, LoadError, load_concepts, load_registry

__all__ = ["Finding", "LoadError", "__version__", "load_concepts", "load_registry"]
