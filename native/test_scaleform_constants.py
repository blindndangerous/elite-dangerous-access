"""Offline invariants for native.scaleform_constants."""
from __future__ import annotations

import unittest

from native import as3_catalog, scaleform_constants as sc, ui_scheduler_registry


class ScaleformConstantsTests(unittest.TestCase):
    def test_build_id_and_registry_rva_match_canonical_modules(self):
        self.assertEqual(sc.BUILD_ID, as3_catalog.BUILD_ID)
        self.assertEqual(sc.REGISTRY_RVA, ui_scheduler_registry.REGISTRY_RVA)

    def test_vtable_tables_and_aliases_are_consistent(self):
        for key in ('activity', 'wrapper', 'handle', 'resource', 'holder', 'movie',
                    'script_root', 'container', 'text', 'movieclip_bridge'):
            self.assertIn(key, sc.VT)
            self.assertGreater(sc.VT[key], 0)
        self.assertEqual(sc.VT['resource'], sc.RESOURCE_VTABLE_RVA)
        self.assertEqual(sc.VT_ABC, sc.FOCUS_DOMAIN_VT['abc'])
        self.assertEqual(sc.VT_FILE, sc.FOCUS_DOMAIN_VT['file'])
        self.assertEqual(sc.MANAGER_VTABLE_RVA, ui_scheduler_registry.MANAGER_VTABLE_RVA)
        self.assertEqual(len(sc.COMPONENT_VTABLE_RVAS), 3)
        self.assertGreater(sc.BUTTON_GROUP_VTABLE_RVA, 0)
        self.assertGreater(sc.TEXT_BRIDGE_VTABLE, 0)
        self.assertGreater(sc.TEXT_INSTANCE_VTABLE, 0)
        self.assertGreater(sc.VECTOR_OBJECT_VTABLE, 0)
        self.assertGreater(sc.VECTOR_STORAGE_VTABLE, 0)
        self.assertGreater(sc.INPUT_CALLBACK_INTERFACE_VTABLE, 0)
        self.assertGreater(sc.INPUT_CALLBACK_REGISTRY_VTABLE, 0)
        self.assertGreater(sc.MAX_NODES, 0)


if __name__ == '__main__':
    unittest.main()
