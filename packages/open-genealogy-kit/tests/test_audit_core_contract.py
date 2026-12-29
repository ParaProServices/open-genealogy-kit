"""docs/INTERFACE-CONTRACT.md prints every public function with the signature it really has."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import re
import unittest
from pathlib import Path

import open_genealogy

CONTRACT = Path(__file__).resolve().parents[3] / "docs" / "INTERFACE-CONTRACT.md"


def _signature(function) -> str:
    """The signature as the contract prints it. Parameters with a leading underscore are hooks for tests."""
    real = inspect.signature(function)
    shown = real.replace(parameters=[p for p in real.parameters.values() if not p.name.startswith("_")])
    return re.sub("['\"]", "", str(shown))


class ContractTests(unittest.TestCase):
    def test_every_public_function_is_printed_with_its_real_signature(self) -> None:
        text = CONTRACT.read_text(encoding="utf-8")
        sections = dict(re.findall(r"^### `(\w+)\.py`\n(.*?)(?=^##)", text, flags=re.MULTILINE | re.DOTALL))
        for module_name in sorted(
            {info.name for info in pkgutil.iter_modules(open_genealogy.__path__) if not info.name.startswith("_")}
            - {"cli"}
        ):
            with self.subTest(module=module_name):
                module = importlib.import_module(f"open_genealogy.{module_name}")
                real = {
                    name: _signature(function)
                    for name, function in inspect.getmembers(module, inspect.isfunction)
                    if function.__module__ == module.__name__ and not name.startswith("_")
                }
                printed = re.findall(r"^- `(\w+)(\(.*?\) -> .+?)`", sections.get(module_name, ""), flags=re.MULTILINE)
                self.assertEqual({name: re.sub("['\"]", "", signature) for name, signature in printed}, real)


if __name__ == "__main__":
    unittest.main()
