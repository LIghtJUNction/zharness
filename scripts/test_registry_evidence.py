import unittest
import tomllib

import audit
from registry_evidence import registry_lock


class RegistryProjectionTests(unittest.TestCase):
    def test_preserves_versions_edges_and_existing_checksums(self):
        source = f'''version = 4

[[package]]
name = "zcall"
version = "0.4.4"
source = "git+{audit.GIT["zcall"]}#{"a"*40}"
dependencies = ["zconv"]

[[package]]
name = "zconv"
version = "0.5.0"
source = "{audit.REGISTRY}"
checksum = "{"b"*64}"
'''.encode()
        self.assertEqual(
            tomllib.loads(registry_lock(source, lambda name, version: "c"*64).decode())["package"],
            [
                {"name": "zcall", "version": "0.4.4", "source": audit.REGISTRY,
                 "checksum": "c"*64, "dependencies": ["zconv"]},
                {"name": "zconv", "version": "0.5.0", "source": audit.REGISTRY, "checksum": "b"*64},
            ],
        )
        with self.assertRaises(ValueError):
            registry_lock(source, lambda *_: "invalid")
        with self.assertRaises(ValueError):
            registry_lock(source.replace(b"LIghtJUNction/zcall", b"other/zcall"), lambda *_: "c"*64)
