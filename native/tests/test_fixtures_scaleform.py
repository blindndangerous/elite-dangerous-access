"""Self-contained synthetic Scaleform memory fixtures for Stage 2 offline unit tests.

Zero live process access, zero Phase 1 module imports.
"""
from __future__ import annotations

from pathlib import Path
import struct

from elite_access.native_client import NativeReadError
from native.hubs.scaleform.as3_catalog import catalog_slots
from native.hubs.scaleform.discovery_packet import CurrentCatalogs
from native.hubs.scaleform.constants import (
    BUILD_ID,
    BUTTON_GROUP_VTABLE_RVA,
    COMPONENT_VTABLE_RVAS,
    INPUT_CALLBACK_INTERFACE_VTABLE as INTERFACE_VTABLE,
    INPUT_CALLBACK_REGISTRY_VTABLE as REGISTRY_VTABLE,
    MANAGER_VTABLE_RVA,
    RESOURCE_VTABLE_RVA,
    TEXT_BRIDGE_VTABLE,
    TEXT_INSTANCE_VTABLE,
    VECTOR_OBJECT_VTABLE,
    VECTOR_STORAGE_VTABLE,
    VT,
)

_OPTIONS_OWNER_VTABLE = 0x0560e3b0
_OPTIONS_SUBOBJECTS = {0x20: 0x0560e460, 0x80: 0x0560e478, 0x88: 0x0560e4d8, 0x90: 0x0560e4f8}


def _handle_hash(handle: int) -> int:
    value = (handle * 0x1001) & 0xFFFFFFFF
    value ^= value >> 22
    value = (value * 0x11) & 0xFFFFFFFF
    value ^= value >> 9
    value = (value * 0x401) & 0xFFFFFFFF
    value ^= value >> 2
    value = (value * 0x81) & 0xFFFFFFFF
    return value ^ (value >> 12)


class MemoryFixture:
    """Invented structure with deliberately different indices and field offsets."""

    module_base = 0x140000000

    def __init__(self, labels=('Start', 'Options', 'Exit')):
        self.data = bytearray(0x200000)
        self.cursor, self.command_id = 0x10000, 0
        self.requests, self.counts, self.on_read = [], {}, None
        self.activity = self.alloc(0x200)
        self.wrapper, self.handle = self.alloc(0x30), self.alloc(0x18)
        self.resource, self.holder = self.alloc(0x3b0), self.alloc(0x20)
        self.movie, self.script_root, self.stage = self.alloc(0x20), self.alloc(0x1a0), self.alloc(0x118)
        for kind in ('activity', 'wrapper', 'handle', 'resource', 'holder', 'movie', 'script_root'):
            self.pack(getattr(self, kind), '<Q', self.module_base + VT[kind])
        self.pack(self.activity + 0x70, '<Q', self.wrapper)
        self.pack(self.activity + 0x79, '<B', 1)
        self.pack(self.activity + 0x80, '<Q', self.module_base + VT['activity_80'])
        self.pack(self.activity + 0xa8, '<Q', self.module_base + VT['activity_a8'])
        self.pack(self.activity + 0x190, '<Q', self.handle)
        self.pack(self.wrapper + 0x28, '<Q', self.resource)
        self.pack(self.handle + 8, '<Q', self.resource)
        self.pack(self.resource + 0x3a8, '<Q', self.holder)
        self.pack(self.holder + 0x18, '<Q', self.movie)
        self.pack(self.movie + 0x18, '<Q', self.script_root)
        self.pack(self.script_root + 0x10, '<Q', self.movie)
        self.pack(self.script_root + 0x198, '<Q', self.stage)
        self.pack(self.stage, '<Q', self.module_base + 0x123450)
        self.root = self.node('rootFresh')
        self.pack(self.root + 0x38, '<Q', self.stage)
        self.pack(self.stage + 0x110, '<Q', self.root)
        self.popup, outer, self.view = self.node('popupContainer', visible=False), self.node(), self.node('viewContainer')
        heading, empty, shell = self.node('contentHeading'), self.node('decoration'), self.node()
        self.navigation, middle, self.row_list = self.node('navigation'), self.node(), self.node()
        self.set_children(self.root, [self.popup, outer])
        self.set_children(outer, [heading, self.view])
        self.set_children(self.view, [empty, shell])
        self.set_children(shell, [self.navigation])
        self.set_children(self.navigation, [middle])
        self.set_children(middle, [self.row_list])
        self.traits = self.alloc(0x100)
        namespace = self.alloc(0x40)
        self.pack(self.traits, '<Q', self.module_base + 0x04eaa590)
        self.pack(self.traits + 0xd8, '<2Q', namespace, self.string('FixtureControl'))
        self.pack(namespace + 0x38, '<Q', self.string('fixture'))
        ancestor, rows = self.alloc(32), self.alloc(4 * 64)
        self.pack(self.traits + 0x28, '<4Q', 4, ancestor, 0, 0)
        self.pack(ancestor, '<4Q', 0, 0, rows, 4)
        self.offsets = {'_isFocused': 0x234, '_enabled': 0x235, '_selectable': 0x236, '_disabledState': 0x238}
        for index, (name, offset) in enumerate(self.offsets.items()):
            self.pack(rows + index * 64, '<QqIi', self.string(name), -1, (6 if name == '_disabledState' else 5) << 6, offset)
        self.controls, self.instances, self.text_buffers, self.sub_labels = [], [], [], []
        for index, text in enumerate(labels):
            row, instance, content = self.node(), self.node(f'instance{901 + index}'), self.node()
            primary, secondary = self.node('labelFieldContainer'), self.node('subLabelFieldContainer', visible=False)
            label = self.node('labelField', kind='text')
            sub_label = self.node('labelField', kind='text')
            self.text_buffers.append(self.set_text(label, text))
            self.set_text(sub_label, 'labelField\r\r')
            self.set_children(row, [self.node('decoration'), instance])
            self.set_children(instance, [content])
            self.set_children(content, [secondary, primary])
            self.set_children(primary, [label])
            self.set_children(secondary, [sub_label])
            as3 = self.alloc(0x300)
            self.pack(row + 0x6d, '<B', 0x50)
            self.pack(row + 0x140, '<4Q', self.module_base + VT['movieclip_bridge'], as3, 0, row)
            self.pack(as3, '<Q', self.module_base + 0x04ec3fe0)
            self.pack(as3 + 0x28, '<Q', self.traits)
            self.pack(as3 + 0x88, '<Q', row)
            self.pack(as3 + 0x234, '<3B', int(index == 1), 1, int(index != 0))
            self.pack(as3 + 0x238, '<i', 0)
            self.controls.append(row)
            self.instances.append(as3)
            self.sub_labels.append(sub_label)
        self.set_children(self.row_list, self.controls)

    def alloc(self, size):
        address = self.cursor
        self.cursor += (size + 15) & ~15
        assert self.cursor < len(self.data)
        return address

    def pack(self, address, fmt, *values):
        struct.pack_into(fmt, self.data, address, *values)

    def string(self, text):
        encoded = text.encode('utf-8')
        node, buffer = self.alloc(40), self.alloc(max(len(encoded), 1))
        self.pack(node, '<Q', buffer)
        self.pack(node + 32, '<I', len(encoded))
        self.data[buffer:buffer + len(encoded)] = encoded
        return node

    def node(self, name=None, kind='container', visible=True):
        address = self.alloc(0x500)
        self.pack(address, '<Q', self.module_base + VT[kind])
        self.pack(address + 0x6a, '<H', 0x4000 if visible else 0)
        if name is not None:
            extra = self.alloc(0x18)
            self.pack(address + 0x70, '<Q', extra)
            self.pack(extra + 0x10, '<Q', self.string(name))
        return address

    def set_children(self, parent, children):
        array = self.alloc(max(16 * len(children), 1))
        self.pack(parent + 0xd8, '<2Q', array, len(children))
        for index, child in enumerate(children):
            self.pack(array + 16 * index, '<Q', child)
            self.pack(child + 0x38, '<Q', parent)

    def set_text(self, display, text):
        encoded = (text + '\0').encode('utf-16-le')
        view, doc, array, paragraph, buffer = (self.alloc(size) for size in (0x18, 0x28, 8, 16, len(encoded)))
        self.pack(display + 0xe0, '<Q', view)
        self.pack(view + 0x10, '<Q', doc)
        self.pack(doc + 0x18, '<2Q', array, 1)
        self.pack(array, '<Q', paragraph)
        self.pack(paragraph, '<2Q', buffer, len(encoded) // 2)
        self.data[buffer:buffer + len(encoded)] = encoded
        return buffer

    def read(self, address, size, slot, owner, span):
        self.command_id += 1
        self.requests.append((address, size, slot, owner, span))
        self.counts[address] = self.counts.get(address, 0) + 1
        if self.on_read:
            self.on_read(address, size, self.counts[address])
        if struct.unpack_from('<Q', self.data, slot)[0] != owner:
            raise NativeReadError('owner_anchor_mismatch')
        if not 0 < size <= 4096 or address < owner or address + size > owner + span:
            raise AssertionError('unbounded fixture read')
        return bytes(self.data[address:address + size])

    def object_fields(self, address, vtable_rva, fields):
        self.command_id += 1
        if struct.unpack_from('<Q', self.data, address)[0] != self.module_base + vtable_rva:
            raise NativeReadError('object_vtable_mismatch')
        return {(offset, size): bytes(self.data[address + offset:address + offset + size]) for offset, size in fields}



class HelpMemory(MemoryFixture):

    def __init__(self, count=4):
        super().__init__()
        self.game = {'pid': 12, 'creation': 34, 'path': str(Path(__file__).resolve())}
        self.build_id, self.packet_id, self.end_failure = BUILD_ID, None, False
        self.catalogs, self.names = {}, {}
        self.root_t = self.make_traits('MainMenuApp', [('content', 3, 0x1a0), ('isOpen', 5, 0x188), ('isClosing', 5, 0x189)])
        self.content_t = self.make_traits('components::Content', [('viewContainer', 3, 0x1b0)])
        self.view_t = self.make_traits('core.components::VBox', [('_content', 3, 0x1c0)])
        self.basic_t = self.make_traits('fixture::MovieClip', [])
        self.panel_t = self.make_traits('components.panels::HMenuPanel', [('menu', 3, 0x260)])
        self.menu_t = self.make_traits('core.components::HMenu', [('_isFocused', 5, 0x230),
            ('_isChildFocused', 5, 0x231), ('_focusedIndex', 6, 0x240), ('_itemRendererContainer', 3, 0x250),
            ('_enabled', 5, 0x232), ('_visibleItemRenderers', 3, 0x268)])
        self.row_t = self.make_traits('components::HMenuGlowButton', [('_isFocused', 5, 0x234),
            ('_enabled', 5, 0x235), ('_selectable', 5, 0x236), ('_skin', 3, 0x258)])
        self.skin_t = self.make_traits('skins::HMenuGlowButtonSkin', [('labelField', 3, 0x240)])
        self.root_info = self.attach(self.root, self.root_t)
        self.content_d, self.view_d, self.inner_d, self.panel_d, self.menu_d, self.renderer_d = [self.node() for _ in range(6)]
        self.content_info = self.attach(self.content_d, self.content_t)
        self.view_info = self.attach(self.view_d, self.view_t)
        self.inner_info = self.attach(self.inner_d, self.basic_t)
        self.panel_info = self.attach(self.panel_d, self.panel_t)
        self.menu_info = self.attach(self.menu_d, self.menu_t)
        self.renderer_info = self.attach(self.renderer_d, self.basic_t)
        self.link(self.root_info, 0x1a0, self.content_info)
        self.link(self.content_info, 0x1b0, self.view_info)
        self.link(self.view_info, 0x1c0, self.inner_info)
        self.link(self.panel_info, 0x260, self.menu_info)
        self.link(self.menu_info, 0x250, self.renderer_info)
        self.pack(int(self.root_info['as3'], 0) + 0x188, '<2B', 1, 0)
        self.pack(int(self.menu_info['as3'], 0) + 0x230, '<3B', 0, 1, 1)
        self.root_padding, self.menu_padding = self.node(), self.node()
        self.set_children(self.root, [self.root_padding])
        self.set_children(self.root_padding, [self.content_d])
        self.set_children(self.content_d, [self.view_d])
        self.set_children(self.view_d, [self.inner_d])
        self.set_children(self.inner_d, [self.panel_d])
        self.set_children(self.panel_d, [self.menu_d])
        self.set_children(self.menu_d, [self.menu_padding])
        self.set_children(self.menu_padding, [self.renderer_d])
        self.rows, self.skins, self.label_nodes, self.label_instances, self.buffers, self.decorations = [], [], [], [], [], []
        labels = ['Report Issue', 'Frontier Support', 'Stuck Recovery', 'Resync local data', 'Additional help']
        for i in range(count):
            d, skin_d, padding, label_d, decoration = self.node(), self.node(), self.node(), self.node(kind='text'), self.node()
            row, skin = self.attach(d, self.row_t), self.attach(skin_d, self.skin_t)
            label = self.attach(label_d, self.basic_t, text=True)
            self.link(row, 0x258, skin)
            self.link(skin, 0x240, label)
            self.pack(int(row['as3'], 0) + 0x234, '<3B', int(i == 0), 1, 1)
            self.set_children(d, [skin_d])
            self.set_children(skin_d, [decoration, padding])
            self.set_children(padding, [label_d])
            # Deliberately unreadable as a semantic node. Only its array pointer
            # may be inspected; a decorative subtree walk would fail this test.
            self.pack(decoration, '<Q', self.module_base + 0xdeadbeef)
            self.buffers.append(self.set_text(label_d, labels[i]))
            self.rows.append(row)
            self.skins.append(skin)
            self.label_nodes.append(label_d)
            self.label_instances.append(label)
            self.decorations.append(decoration)
        self.set_children(self.renderer_d, [int(row['display'], 0) for row in self.rows])
        self.vector = self.alloc(0x78)
        self.pack(self.vector, '<Q', self.module_base + VECTOR_OBJECT_VTABLE)
        self.pack(self.vector + 0x40, '<Q', self.module_base + VECTOR_STORAGE_VTABLE)
        self.pack(int(self.menu_info['as3'], 0) + 0x268, '<Q', self.vector)
        self.set_logical_rows(self.rows)
        self.set_index(0)
        # Metadata catalogs use the same read contract; no game/process exists.
        for item in (self.root_info, self.content_info, self.view_info, self.panel_info,
                     self.menu_info, *self.rows, *self.skins):
            t = int(item['traits'], 0)
            if t not in self.catalogs:
                self.catalogs[t] = catalog_slots(self.read, build_id=BUILD_ID,
                    instance=int(item['as3'], 0), instance_owner_slot=int(item['owner_slot'], 0), traits=t)
        self.plan = CurrentCatalogs()
        self.plan.all_catalogs = list(self.catalogs.values())
        self.command_id, self.requests, self.counts = 0, [], {}

    def make_traits(self, qualified, fields):
        t, namespace = self.alloc(0x100), self.alloc(0x40)
        uri, name = qualified.rsplit('::', 1) if '::' in qualified else ('', qualified)
        self.pack(t, '<Q', self.module_base + 0x04eaa590)
        self.pack(t + 0xd8, '<2Q', namespace, self.string(name))
        self.pack(namespace + 0x38, '<Q', self.string(uri))
        array = self.alloc(max(64 * len(fields), 1))
        self.pack(t + 0x28, '<4Q', 0, 0, array, len(fields))
        for index, (field, kind, offset) in enumerate(fields):
            self.pack(array + 64 * index, '<QqIi', self.string(field), -1, kind << 6, offset)
        self.names[t] = qualified
        return t

    def attach(self, d, traits, text=False):
        s, index = self.alloc(0x400), 0x52 if text else 0x50
        self.pack(d + 0x6d, '<B', index)
        interface = d + index * 4
        self.pack(interface, '<4Q', self.module_base + (TEXT_BRIDGE_VTABLE if text else VT['movieclip_bridge']), s, 0, d)
        self.pack(s, '<Q', self.module_base + (TEXT_INSTANCE_VTABLE if text else 0x04ec3fe0))
        self.pack(s + 0x28, '<Q', traits)
        self.pack(s + 0x88, '<Q', d)
        return {'as3': hex(s), 'owner_slot': hex(interface + 8), 'traits': hex(traits), 'display': hex(d),
                'class': {'qualified_name': self.names[traits]}}

    def link(self, parent, offset, child):
        slot = int(parent['as3'], 0) + offset
        self.pack(slot, '<Q', int(child['as3'], 0))
        child['owner_slot'] = hex(slot)

    def set_index(self, index, flags=True):
        self.pack(int(self.menu_info['as3'], 0) + 0x240, '<i', index)
        if flags:
            for i, row in enumerate(self.rows):
                self.pack(int(row['as3'], 0) + 0x234, '<B', int(i == index))

    def set_logical_rows(self, rows):
        self.vector_data = self.alloc(max(32 * len(rows), 1))
        self.pack(self.vector + 0x58, '<3Q', self.vector_data, len(rows), len(rows))
        for index, row in enumerate(rows):
            # The upper dword is opaque Value metadata, not a pointer or kind.
            self.pack(self.vector_data + 32 * index, '<II3Q', 0xc, 0x2f, 0, int(row['as3'], 0), 0)



class ButtonMemory:
    def __init__(self, count=2):
        self.base, self.resource, self.slot = 0x140000000, 0x20000, 0x10000
        self.manager, self.component = 0x30000, 0x40000
        self.group, self.sentinel = self.manager + 0x5B0, self.manager + 0x5D8
        self.nodes = [0x60000 + 0x100 * i for i in range(count)]
        self.resources = [self.resource] + [0x80000 + 0x1000 * i for i in range(count - 1)]
        if count == 0:
            self.resources = []
        self.data, self.requests, self.time = {}, [], 10.0
        self.before = self.after = None
        self.put(self.slot, struct.pack('<Q', self.resource))
        self.put(self.manager, bytes(0x800))
        self.put(self.component, bytes(0x158))
        self.q(self.manager, self.base + MANAGER_VTABLE_RVA)
        self.q(self.manager + 0x760, self.component)
        self.q(self.manager + 0x790, self.component + 0x58)
        for offset, vtable in COMPONENT_VTABLE_RVAS:
            self.q(self.component + offset, self.base + vtable)
        self.q(self.component + 0x150, self.manager)
        self.q(self.group, self.base + BUTTON_GROUP_VTABLE_RVA)
        for offset, value in ((8, 1), (16, 2), (24, 4), (32, 8)):
            self.q(self.group + offset, value)
        self.q(self.sentinel, self.nodes[0] if count else self.sentinel)
        self.q(self.sentinel + 8, self.nodes[-1] if count else self.sentinel)
        self.put(self.group + 0x39, b'\1')
        self.put(self.group + 0x3C, struct.pack('<I', int(count > 0)))
        self.make_resource(self.resource, 0x100000, flags=8, priority=-15)
        for index, (node, resource) in enumerate(zip(self.nodes, self.resources)):
            if index:
                self.make_resource(resource, 0x100000 + index * 0x100,
                                   flags=0, priority=index - 10)
            self.put(node, struct.pack('<QQQ',
                self.nodes[index + 1] if index + 1 < count else self.sentinel,
                self.nodes[index - 1] if index else self.sentinel, resource))

    def make_resource(self, resource, metadata, *, flags=0, priority=0, tie=0.0):
        self.put(resource, bytes(0x488))
        self.q(resource, self.base + RESOURCE_VTABLE_RVA)
        self.q(resource + 0x100, self.manager)
        self.q(resource + 0x108, metadata)
        self.q(resource + 0xE0, flags)
        self.put(resource + 0x478, b'\1')
        self.put(metadata, bytes(0x1C))
        self.put(metadata + 0x14, struct.pack('<h', priority))
        self.put(metadata + 0x18, struct.pack('<f', tie))

    def put(self, address, data):
        self.data.update({address + i: byte for i, byte in enumerate(data)})

    def q(self, address, value):
        self.put(address, struct.pack('<Q', value))

    def raw(self, address, size):
        return bytes(self.data[address + i] for i in range(size))

    def read(self, address, size, slot, owner, span):
        request = (address, size, slot, owner, span)
        self.requests.append(request)
        if self.before:
            self.before(request)
        if int.from_bytes(self.raw(slot, 8), 'little') != owner:
            raise RuntimeError('fixture_owner_changed')
        assert owner <= address and address + size <= owner + span
        value = self.raw(address, size)
        if self.after:
            self.after(request)
        return value



class GroupMemory(ButtonMemory):
    """Reuse the independently built linked list with a genuine C+150 owner."""

    def __init__(self, count=2):
        super().__init__(count)
        self.command_id = 0
        self.module_base = self.base

    def read(self, *args):
        self.command_id += 1
        return super().read(*args)

    @property
    def descriptor(self):
        return {'manager': hex(self.manager),
                'manager_owner_slot': hex(self.component + 0x150),
                'component': hex(self.component)}



class OptionsMemory(MemoryFixture):
    make_traits, attach, link = HelpMemory.make_traits, HelpMemory.attach, HelpMemory.link

    def __init__(self, *, leaf_class='frontend.components::ComboBoxItemRenderer', leaf_child_slot=False):
        super().__init__(labels=())
        self.names = {}
        self.game = {'pid': 417, 'creation': 863, 'path': str(Path(__file__).resolve())}
        self.build_id, self.packet_id, self.end_failure = BUILD_ID, None, False
        self.digest = 'fixture-not-an-executable'
        self.pack(self.activity, '<Q', self.module_base + _OPTIONS_OWNER_VTABLE)
        for offset, vt in _OPTIONS_SUBOBJECTS.items():
            self.pack(self.activity + offset, '<Q', self.module_base + vt)
        self.pack(self.stage, '<Q', self.module_base + 0x04ea1958)
        self.root_t = self.make_traits('OptionScreen2App', [('content', 3, 0x320),
            ('isOpen', 5, 0x315), ('isClosing', 5, 0x316)])
        self.scope_t = self.make_traits('fixture::SettingsScope', [('_isFocused', 5, 0x2a0),
            ('_isChildFocused', 5, 0x2a1), ('_mostRecentlyFocusedChild', 3, 0x2b8)])
        self.list_t = self.make_traits('frontend.components::OptionList', [('_isFocused', 5, 0x2c0),
            ('_isChildFocused', 5, 0x2c1), ('_enabled', 5, 0x2c2), ('_focusedIndex', 6, 0x2d4),
            ('_itemRendererContainer', 3, 0x300), ('_visibleItemRenderers', 3, 0x318)])
        fields = [('_isFocused', 5, 0x2e1), ('_enabled', 5, 0x2e2), ('_skin', 3, 0x2f8)]
        if leaf_child_slot:
            fields.append(('_isChildFocused', 5, 0x2e3))
        self.leaf_t = self.make_traits(leaf_class, fields)
        self.skin_t = self.make_traits('fixture::PaletteSkin', [('nativeTextField', 3, 0x338)])
        self.basic_t = self.make_traits('fixture::DisplayObject', [])
        self.root_info = self.attach(self.root, self.root_t)
        self.content_d, self.list_d, self.renderer_d = [self.node() for _ in range(3)]
        self.content = self.attach(self.content_d, self.scope_t)
        self.list_info = self.attach(self.list_d, self.list_t)
        self.renderer = self.attach(self.renderer_d, self.basic_t)
        self.link(self.root_info, 0x320, self.content)
        self.link(self.content, 0x2b8, self.list_info)
        self.link(self.list_info, 0x300, self.renderer)
        self.pack(self.s(self.root_info) + 0x315, '<2B', 1, 0)
        self.pack(self.s(self.content) + 0x2a0, '<2B', 0, 1)
        self.pack(self.s(self.list_info) + 0x2c0, '<3B', 0, 1, 1)
        self.set_children(self.root, [self.content_d])
        self.set_children(self.content_d, [self.list_d])
        self.set_children(self.list_d, [self.renderer_d])
        self.rows, self.leaves, self.skins, self.labels, self.buffers = [], [], [], [], []
        self.texts = ['Fixture palette alpha', 'Invented mapping \u03b2', 'Test choice seven']
        for index, text in enumerate(self.texts):
            row_d, leaf_d, skin_d, padding = [self.node() for _ in range(4)]
            text_d = self.node(kind='text')
            row = self.attach(row_d, self.scope_t)
            leaf = self.attach(leaf_d, self.leaf_t)
            skin = self.attach(skin_d, self.skin_t)
            label = self.attach(text_d, self.basic_t, text=True)
            self.link(row, 0x2b8, leaf)
            self.link(leaf, 0x2f8, skin)
            self.link(skin, 0x338, label)
            self.pack(self.s(row) + 0x2a0, '<2B', 0, int(index == 1))
            self.pack(self.s(leaf) + 0x2e1, '<2B', int(index == 1), 1)
            if leaf_child_slot:
                self.pack(self.s(leaf) + 0x2e3, '<B', 0)
            self.set_children(row_d, [leaf_d])
            self.set_children(leaf_d, [skin_d])
            self.set_children(skin_d, [padding])
            self.set_children(padding, [text_d])
            self.buffers.append(self.set_text(text_d, text))
            self.rows.append(row); self.leaves.append(leaf); self.skins.append(skin); self.labels.append(label)
        # Rendering order deliberately differs from the OptionList index.
        self.set_children(self.renderer_d, [int(row['display'], 0) for row in reversed(self.rows)])
        self.vector = self.alloc(0x78)
        self.pack(self.vector, '<Q', self.module_base + VECTOR_OBJECT_VTABLE)
        self.pack(self.vector + 0x40, '<Q', self.module_base + VECTOR_STORAGE_VTABLE)
        self.pack(self.s(self.list_info) + 0x318, '<Q', self.vector)
        self.vector_data = self.alloc(32 * len(self.rows))
        self.pack(self.vector + 0x58, '<3Q', self.vector_data, len(self.rows), len(self.rows))
        for index, row in enumerate(self.rows):
            self.pack(self.vector_data + index * 32, '<II3Q', 0xc, 0x47, 0, self.s(row), 0)
        self.set_index(1)
        self.command_id, self.requests, self.counts = 0, [], {}

    @staticmethod
    def s(item):
        return int(item['as3'], 0)

    def set_index(self, index):
        self.pack(self.s(self.list_info) + 0x2d4, '<i', index)
        for i, (row, leaf) in enumerate(zip(self.rows, self.leaves)):
            self.pack(self.s(row) + 0x2a1, '<B', int(i == index))
            self.pack(self.s(leaf) + 0x2e1, '<B', int(i == index))



class RegisteredOptionsMemory(OptionsMemory):
    """Current Options graph plus an independently allocated manager/registry."""

    def __init__(self, count=2):
        super().__init__()
        self.manager, self.component = self.alloc(0x800), self.alloc(0x158)
        self.group, self.sentinel = self.manager + 0x5b0, self.manager + 0x5d8
        self.pack(self.manager, '<Q', self.module_base + MANAGER_VTABLE_RVA)
        self.pack(self.manager + 0x760, '<Q', self.component)
        self.pack(self.manager + 0x790, '<Q', self.component + 0x58)
        for offset, vt in COMPONENT_VTABLE_RVAS:
            self.pack(self.component + offset, '<Q', self.module_base + vt)
        self.pack(self.component + 0x150, '<Q', self.manager)
        self.pack(self.group, '<5Q', self.module_base + BUTTON_GROUP_VTABLE_RVA, 1, 2, 4, 8)
        self.resources = [self.alloc(0x800) for _ in range(count)]
        self.resource = self.resources[0]
        self.button_nodes = [self.alloc(24) for _ in self.resources]
        for index, (resource, node) in enumerate(zip(self.resources, self.button_nodes)):
            metadata = self.alloc(0x20)
            self.pack(resource, '<Q', self.module_base + RESOURCE_VTABLE_RVA)
            self.pack(resource + 0x100, '<2Q', self.manager, metadata)
            self.pack(resource + 0x110, '<Q', resource)
            self.pack(resource + 0xe0, '<Q', 8 if index == 0 else 0)
            self.pack(resource + 0x478, '<B', 1)
            self.pack(metadata + 0x14, '<h', index - 12)
            self.pack(metadata + 0x18, '<f', index / 4)
            self.pack(node, '<3Q',
                      self.button_nodes[index + 1] if index + 1 < count else self.sentinel,
                      self.button_nodes[index - 1] if index else self.sentinel, resource)
        self.pack(self.sentinel, '<2Q', self.button_nodes[0], self.button_nodes[-1])
        self.pack(self.group + 0x3c, '<I', 1)
        self.pack(self.resource + 0x3a8, '<Q', self.holder)
        # Preserve the old Activity path for the explicit compatibility test.
        self.pack(self.wrapper + 0x28, '<Q', self.resource)
        self.pack(self.handle + 8, '<Q', self.resource)
        self.pack(self.resource + 0x788, '<I', 0x18273645)
        method_table, method_values = self.alloc(24), self.alloc(32)
        self.pack(self.root_t + 0xb8, '<Q', method_table)
        self.pack(method_table, '<3Q', self.root_t, method_values, 1)
        self.install_registry()
        self.object_calls = []
        self.forbid_activity = True
        self.command_id, self.requests, self.counts = 0, [], {}

    def install_registry(self):
        # Native callback storage is intentionally different from AS3 root
        # methods. The root fixture has no named input methods; that absence
        # must not erase or reinterpret the Resource's current opaque Values.
        self.registry, self.buckets = self.alloc(0x98), self.alloc(17 * 8)
        self.hash_nodes = [self.alloc(0x20), self.alloc(0x20)]
        self.callback = self.alloc(0x40)
        self.handles = (19825, 19824)
        self.pack(self.resource + 0x4e0, '<Q', self.module_base + INTERFACE_VTABLE)
        self.pack(self.resource + 0x5c0, '<Q', self.resource)
        self.pack(self.resource + 0x600, '<Q', self.registry)
        self.pack(self.resource + 0x648, '<2H', *self.handles)
        self.pack(self.registry, '<Q', self.module_base + REGISTRY_VTABLE)
        self.pack(self.registry + 0x10, '<Q', self.resource + 0x4e0)
        self.pack(self.registry + 0x30, '<2Q', self.buckets, 17)
        self.pack(self.registry + 0x48, '<Q', 2)
        self.pack(self.registry + 0x58, '<B', 1)
        for index in range(17):
            self.pack(self.buckets + index * 8, '<Q', self.buckets + index * 8)
        for node, handle in zip(self.hash_nodes, self.handles):
            slot = self.buckets + 8 * (_handle_hash(handle) % 17)
            self.pack(node, '<QH', struct.unpack_from('<Q', self.data, slot)[0], handle)
            self.pack(slot, '<Q', node)
            self.pack(node + 0x10, '<2Q', node + 0x10, node + 0x10)
        sentinel = self.hash_nodes[0] + 0x10
        self.pack(sentinel, '<2Q', self.callback, self.callback)
        self.pack(self.callback, '<2Q', sentinel, sentinel)
        self.pack(self.callback + 0x20, '<Q', 0x71000)
        self.pack(self.callback + 0x28, '<I', 0x49)
        self.pack(self.callback + 0x30, '<2Q', 0x72002, 321)

    @property
    def descriptor(self):
        return {'manager': hex(self.manager),
                'manager_owner_slot': hex(self.component + 0x150),
                'component': hex(self.component)}

    @property
    def seed(self):
        return {'resource': hex(self.resource),
                'resource_owner_slot': hex(self.button_nodes[0] + 16),
                'manager': hex(self.manager)}

    def object_fields(self, address, vtable_rva, fields):
        self.object_calls.append((address, vtable_rva, tuple(fields)))
        if self.forbid_activity:
            raise AssertionError('registered route attempted an Activity/object bootstrap')
        return super().object_fields(address, vtable_rva, fields)

