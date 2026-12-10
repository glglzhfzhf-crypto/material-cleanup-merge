# SPDX-License-Identifier: GPL-3.0-or-later
"""Material-only substitutions along linked geometry paths. No evaluated geometry."""
import bpy

CODE_VERSION = (1, 0, 0)
_FAILURES = (AttributeError, KeyError, RuntimeError, TypeError, ValueError, ReferenceError)


def writable(id_):
    return bool(id_ and id_.library is None and id_.is_editable and
                not id_.is_evaluated and not id_.is_runtime_data and
                (not id_.override_library or not id_.override_library.is_system_override))


class MaterialPath:
    def __init__(self, source, dest):
        self.source, self.dest = source, dest
        self.memo = {}
        self.active = set()
        self.copies = []
        self.changes = 0
        self.errors = []

    def apply(self):
        # Local collections and objects may also be uninstanced assets or source
        # objects for a modifier. Include them, but never edit linked IDs in place.
        roots = [s.collection for s in bpy.data.scenes if writable(s)]
        roots += [x for ids in (bpy.data.collections, bpy.data.objects, bpy.data.node_groups)
                  for x in ids if writable(x)]
        for x in roots:
            self.visit(x)
        # A writable datablock may exist without an object using it.
        for x in bpy.data.user_map(subset=[self.source]).get(self.source, ()):
            if writable(x) and not isinstance(x, bpy.types.Object) and hasattr(x, 'materials'):
                self.visit(x)
        # Remove detached temporary copies left by an uneditable parent or a failed RNA write.
        # Do this leaves-to-roots to a fixed point using explicit known IDs only.
        while True:
            unused = [x for x in self.copies if x.users == 0]
            if not unused:
                break
            bpy.data.batch_remove(ids=unused)
            self.copies = [x for x in self.copies if all(x is not y for y in unused)]
        return self.changes, len(self.copies), self.errors

    def visit(self, x):
        if not isinstance(x,(bpy.types.Object, bpy.types.Collection, bpy.types.GeometryNodeTree)) and not (
            x and hasattr(x, 'materials') and not isinstance(x,bpy.types.Material)
        ):
            return x
        if x in self.memo:
            return self.memo[x]
        if x in self.active:
            return x
        self.active.add(x)
        before = self.changes
        self.memo[x] = x
        try:
            if isinstance(x, bpy.types.Collection):
                self.collection(x)
            elif isinstance(x, bpy.types.Object):
                self.object(x)
            elif isinstance(x, bpy.types.GeometryNodeTree):
                self.tree(x)
            elif writable(x):
                for i, m in enumerate(x.materials):
                    if m == self.source:
                        self.try_write(x, lambda w, i=i: w.materials.__setitem__(i, self.dest))
        except _FAILURES as err:
            self.errors.append(f'{x.name_full}: {err}')
        finally:
            self.active.discard(x)
        return self.memo[x]

    def owner(self, x):
        if writable(x):
            return x
        if x.override_library or not x.library or x.is_runtime_data or x.is_evaluated:
            raise RuntimeError('cannot edit this Library Override or runtime data')
        if self.memo[x] == x:
            clone = x.copy()
            if clone.library or not writable(clone):
                raise RuntimeError('Blender did not create an editable local reference')
            self.memo[x] = clone
            self.copies.append(clone)
            clone.use_fake_user = False
            if clone.asset_data:
                clone.asset_clear()
        return self.memo[x]

    def try_write(self, x, fn):
        try:
            w = self.owner(x)
            fn(w)
            # Only count changes to local roots or existing local owners.
            # Changes inside copies don't count unless a local owner adopts them.
            if w == x:
                self.changes += 1
        except _FAILURES as err:
            self.errors.append(f'{x.name_full}: {err}')

    @staticmethod
    def swap(container, before, after):
        if not any(x == after for x in container):
            container.link(after)
        try:
            container.unlink(before)
        except _FAILURES:
            if any(x == after for x in container):
                container.unlink(after)
            raise

    def collection(self, x):
        for kind in ('objects','children'):
            for old in list(getattr(x, kind)):
                new = self.visit(old)
                if new != old:
                    self.try_write(x, lambda w,k=kind,a=old,b=new: self.swap(getattr(w,k),a,b))

    def object(self, x):
        data = x.data
        if writable(data):
            self.visit(data)
        for i, slot in enumerate(x.material_slots):
            if slot.material != self.source:
                continue
            def set_slot(w,i=i):
                s = w.material_slots[i]
                old_link, old_mat = s.link, s.material
                try:
                    s.link = 'OBJECT'
                    s.material = self.dest
                    if s.material != self.dest:
                        raise RuntimeError('object material slot did not update')
                except _FAILURES:
                    s.link = old_link
                    if old_link == 'OBJECT':
                        s.material = old_mat
                    raise
            self.try_write(x, set_slot)
        inst = x.instance_collection
        if inst:
            new = self.visit(inst)
            if new != inst:
                self.try_write(x, lambda w: setattr(w,'instance_collection',new))
        for mod in x.modifiers:
            if mod.type != 'NODES':
                continue
            n = mod.name
            ng = self.visit(mod.node_group)
            # Read overrides first; changing a modifier's tree may refresh its sockets.
            props = {}
            inputs = getattr(getattr(mod,'properties',None),'inputs',None)
            if mod.node_group and inputs is not None:
                for sock in mod.node_group.interface.items_tree:
                    if sock.item_type!='SOCKET' or sock.in_out!='INPUT':
                        continue
                    prop = getattr(inputs,sock.identifier,None)
                    val = getattr(prop,'value',None)
                    if isinstance(val,(bpy.types.Material,bpy.types.Object,bpy.types.Collection)):
                        new = self.value(val)
                        if new != val:
                            props[sock.identifier] = new
            if ng != mod.node_group or props:
                def set_modifier(w):
                    target = w.modifiers[n]
                    if ng != target.node_group:
                        target.node_group = ng
                    for k, val in props.items():
                        getattr(target.properties.inputs,k).value = val
                    w.update_tag()
                self.try_write(x, set_modifier)

    def value(self, v):
        return self.dest if v == self.source else self.visit(v)

    def tree(self, x):
        for n in x.nodes:
            if getattr(n,'node_tree',None):
                sub = self.visit(n.node_tree)
                if sub != n.node_tree:
                    name = n.name
                    self.try_write(x, lambda w: setattr(w.nodes[name],'node_tree',sub))
            for i, sock in enumerate(n.inputs):
                val = getattr(sock,'default_value',None)
                if not isinstance(val,(bpy.types.Material,bpy.types.Object,bpy.types.Collection)):
                    continue
                new = self.value(val)
                if new != val:
                    name = n.name
                    self.try_write(x, lambda w,i=i: setattr(w.nodes[name].inputs[i],'default_value',new))
        for i, item in enumerate(x.interface.items_tree):
            v = getattr(item,'default_value',None)
            if isinstance(v,(bpy.types.Material,bpy.types.Object,bpy.types.Collection)):
                new = self.value(v)
                if new != v:
                    self.try_write(x, lambda w,i=i: setattr(w.interface.items_tree[i],'default_value',new))



def apply_paths(mapping, delete_originals, action):
    # Imported lazily to avoid a version-helper import cycle.
    from .core import edit_ok, purge_ok, set_free
    done = removed = kept = 0
    errors = []
    for source, dst in mapping.items():
        name = source.name_full
        localized = dst is None
        try:
            if localized:
                dst = source.copy()
                if not edit_ok(dst):
                    raise RuntimeError('could not create a local material')
                set_free(dst)
            changed, copies, detail = MaterialPath(source, dst).apply()
            errors.extend(detail)
            if not changed:
                if localized and purge_ok(dst):
                    bpy.data.materials.remove(dst, do_unlink=False)
                errors.append(f'{name}: no editable route from this file')
                continue
            done += 1
            if source.library:
                kept += 1
            elif delete_originals and action != 'UNLOCK':
                if source.users == int(source.use_fake_user) and not source.use_extra_user:
                    set_free(source)
                    if purge_ok(source):
                        bpy.data.materials.remove(source, do_unlink=False)
                        removed += 1
                else:
                    errors.append(f'{name}: original retained by an unmodified reference')
        except _FAILURES as err:
            errors.append(f'{name}: {err}')
    return done, removed, kept, errors

