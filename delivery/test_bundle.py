import ast
from pathlib import Path
import re
import unittest

DELIVERY = Path(__file__).resolve().parent
BUILD = DELIVERY.parent / "desktop" / "build.sh"


def local_imports(path):
    names = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return {name for name in names if (DELIVERY / f"{name}.py").is_file()}


class BundleTests(unittest.TestCase):
    def test_every_module_the_engine_imports_is_copied_into_the_mac_app(self):
        listed = re.search(r'"\$repo/delivery/"\{([^}]*)\}\.py', BUILD.read_text())
        self.assertIsNotNone(listed)
        bundled = set(listed[1].split(","))
        needed, pending = set(), ["launchtower"]
        while pending:
            name = pending.pop()
            if name in needed:
                continue
            needed.add(name)
            pending.extend(local_imports(DELIVERY / f"{name}.py"))
        self.assertEqual(set(), needed - bundled, "build.sh does not copy these modules into the app")


if __name__ == "__main__":
    unittest.main()
