"""Verified build-bound Scaleform AS3 vtable RVAs and structural constants.

Single runtime source for Scaleform/AS3 constants previously scattered across
Phase 1 probes. All RVAs are locked strictly to ``BUILD_ID`` in
``native.as3_catalog``.
"""
from __future__ import annotations

from native.as3_catalog import BUILD_ID
from native.ui_scheduler_registry import REGISTRY_RVA

VT = {
    'activity': 0x05615010,
    'activity_80': 0x056150d0,
    'activity_a8': 0x05615118,
    'wrapper': 0x05694360,
    'handle': 0x055e7848,
    'resource': 0x05694e38,
    'holder': 0x051c30f0,
    'movie': 0x04e9a810,
    'script_root': 0x04ea2020,
    'container': 0x04e9d4c8,
    'text': 0x058bbe50,
    'movieclip_bridge': 0x04ea15c0,
}

HEAD_FIELDS = ((0x70, 8), (0x79, 1), (0x80, 8), (0xa8, 8), (0x190, 8))

FIELD_TYPES = {
    '_enabled': 'boolean',
    '_focusable': 'boolean',
    '_isFocused': 'boolean',
    '_selectable': 'boolean',
    '_toggled': 'boolean',
    '_disabledState': 'int32',
}

HINT_NAMES = (
    'viewContainer',
    'navigation',
    'labelFieldContainer',
    'labelField',
    'subLabelFieldContainer',
    'popupContainer',
)

FOCUS_DOMAIN_VT = {
    'file': 0x04ea0118,
    'abc': 0x04ea1ff8,
    'namespace': 0x04ea78c0,
    'domain': 0x04ea01e0,
    'class_descriptor': 0x04eaa608,
    'instance_traits': 0x04eaa590,
    'class': 0x04eaa310,
    'class_object_traits': 0x04eaa518,
}

VT_FILE = FOCUS_DOMAIN_VT['file']
VT_ABC = FOCUS_DOMAIN_VT['abc']

VT_CLASS = 0x04eaa668
VT_GLOBAL = 0x04eaa310
VT_GLOBAL_TRAITS = 0x04eaa518
VT_CLASS_TRAITS = 0x04eaa608

RESOURCE_VTABLE_RVA = 0x5694E38
MANAGER_VTABLE_RVA = 0x5695230
COMPONENT_VTABLE_RVAS = ((0, 0x56C1DD0), (8, 0x56C1E00), (0x58, 0x56C1F00))
BUTTON_GROUP_VTABLE_RVA = 0x5694788
MAX_NODES = 32

TEXT_INSTANCE_VTABLE = 0x04eca5e0
TEXT_BRIDGE_VTABLE = 0x04ea30c8
VECTOR_OBJECT_VTABLE = 0x04eb0f40
VECTOR_STORAGE_VTABLE = 0x04eb0638

INPUT_CALLBACK_INTERFACE_VTABLE = 0x05694cc0
INPUT_CALLBACK_REGISTRY_VTABLE = 0x056947c8

__all__ = [
    'BUILD_ID',
    'BUTTON_GROUP_VTABLE_RVA',
    'COMPONENT_VTABLE_RVAS',
    'FIELD_TYPES',
    'FOCUS_DOMAIN_VT',
    'HEAD_FIELDS',
    'HINT_NAMES',
    'INPUT_CALLBACK_INTERFACE_VTABLE',
    'INPUT_CALLBACK_REGISTRY_VTABLE',
    'MANAGER_VTABLE_RVA',
    'MAX_NODES',
    'REGISTRY_RVA',
    'RESOURCE_VTABLE_RVA',
    'TEXT_BRIDGE_VTABLE',
    'TEXT_INSTANCE_VTABLE',
    'VECTOR_OBJECT_VTABLE',
    'VECTOR_STORAGE_VTABLE',
    'VT',
    'VT_ABC',
    'VT_CLASS',
    'VT_CLASS_TRAITS',
    'VT_FILE',
    'VT_GLOBAL',
    'VT_GLOBAL_TRAITS',
]
