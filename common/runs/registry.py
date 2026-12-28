"""Find and load the processors."""

import logging
from importlib import import_module
from pathlib import Path

from processors.base import ProcessorBase
from processors.registry import ProcessorRegistry

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]


def is_known_processor(registry: ProcessorRegistry, name: str) -> bool:
    """Check a processor name, and log the available names if it is wrong."""
    if registry.get_by_name(name):
        return True
    logger.error("Unknown processor '%s'", name)
    logger.info("Available processors:")
    for p in registry.get_all_processors():
        logger.info("  - %s", p.get_name())
    return False


def load_all_processors(registry: ProcessorRegistry, quiet: bool = False) -> None:
    """Load and register all available processors

    Args:
        registry: ProcessorRegistry instance to register processors with
        quiet: If True, suppress status messages (used in worker processes)
    """
    processors_loaded = []
    processors_failed = []

    # Try to load each processor
    processors_dir = REPO_ROOT / "processors"

    for pkg_dir in sorted(
        (
            d
            for d in processors_dir.iterdir()
            if d.is_dir() and (d / "processor.py").exists()
        ),
        key=lambda x: x.name,
    ):
        pkg = pkg_dir.name
        module_name = f"processors.{pkg}.processor"
        try:
            module = import_module(module_name)
            # Find the processor class (subclass of ProcessorBase) in the module
            processor_class = None
            for name, obj in vars(module).items():
                if (
                    isinstance(obj, type)
                    and issubclass(obj, ProcessorBase)
                    and obj is not ProcessorBase
                    and not name.startswith("_")
                ):
                    processor_class = obj
                    break
            if processor_class:
                registry.register(processor_class)
                processors_loaded.append(pkg)
            else:
                processors_failed.append((pkg, "No ProcessorBase subclass found"))
        except ImportError as e:
            processors_failed.append((pkg, f"Import error: {e}"))
        except Exception as e:
            processors_failed.append((pkg, f"Error: {e}"))

    # Report loading status (only if not in quiet mode)
    if not quiet:
        if processors_loaded:
            logger.info("Loaded %d processor(s)", len(processors_loaded))

        if processors_failed:
            logger.warning(
                "Warning: %d processor(s) failed to load:", len(processors_failed)
            )
            for name, error in processors_failed:
                logger.warning("  - %s: %s", name, error)
