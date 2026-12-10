# SPDX-License-Identifier: GPL-3.0-or-later
import re
from array import array
from collections import defaultdict
from dataclasses import dataclass, field

import bpy

from . import classify

CATEGORIES = classify.CATEGORIES
LABELS = {x[0]:x[1] for x in CATEGORIES}
CAT_KEY = "swbaek_cmf_category"

def edit_ok(block):
    return (block is not None and block.library is None and
            block.override_library is None and bool(getattr(block, "is_editable", False)))


def protected(mat):
    return not edit_ok(mat) or bool(mat.asset_data or mat.use_fake_user or mat.use_extra_user)


def principled(mat):
    tree = mat.node_tree
    if tree is None:
        return None
    for node in tree.nodes:
        if node.bl_idname == 'ShaderNodeOutputMaterial' and node.is_active_output:
            sock = node.inputs.get('Surface')
            if sock and len(sock.links) == 1:
                n = sock.links[0].from_node
                if n.bl_idname == 'ShaderNodeBsdfPrincipled':
                    return n
    return None


def number(node, name):
    socket = node.inputs.get(name) if node else None
    v = getattr(socket, 'default_value', None)
    return float(v) if socket and not socket.is_linked and isinstance(v, (int, float)) else None


def contextual_hint(usage):
    if usage is None:
        return None
    names=[ob.name for ob in (usage.applied | usage.unknown)]
    if not names or len(names)>24:
        return None
    answers=[]
    for name in names:
        role=classify.asset_role(name)
        if role:
            answers.append(('OTHER',role[0]))
            continue
        cat,evidence=classify.match_name(name)
        if cat not in {None,'UNKNOWN','OTHER','PAD','COATING'}:
            answers.append((cat,''))
    if answers and len(set(answers))==1 and (len(names)==1 or len(answers)==len(names)):
        return answers[0]
    return None


def classification(mat, manual=True, usage=None):
    saved = mat.get(CAT_KEY) if manual else None
    if saved in LABELS:
        return saved, 'Manual category'
    key, clue = classify.match_name(mat.name)
    if key == 'UNKNOWN':
        return key, clue
    if key:
        return key, 'Name: ' + clue
    # A previous meaningful name is a useful fallback for labels such as
    # "White", never an override for the current name or for a conflict.
    original=mat.get('swbaek_cmf_original_name','')
    if isinstance(original,str) and original and original!=mat.name:
        previous,evidence=classify.match_name(original)
        if previous and previous!='UNKNOWN':
            return previous, 'Original name: ' + evidence
    n = principled(mat)
    metallic = number(n, "Metallic") or 0.0
    transmission = number(n, "Transmission Weight") or 0.0
    if metallic >= .85 and transmission >= .85:
        return 'UNKNOWN', 'Conflicting shader clues'
    if metallic >= .85:
        return 'METAL', f'Shader: metallic {metallic:.2f}'
    if transmission >= .85:
        return 'GLASS', f'Shader: transmission {transmission:.2f}'
    from . import naming
    kind,evidence=naming.shader_profile(mat)
    if kind:
        return kind, 'Active shader: '+(evidence or kind.title())
    role=contextual_hint(usage)
    if role:
        return role[0], 'Applied object: '+(role[1] or LABELS[role[0]])
    return 'UNKNOWN', 'No clear name, shader, or usage clue'


def category(mat, manual=True):
    return classification(mat, manual)[0]

def scalar(v):
    if isinstance(v, (bool, int, float, str)):
        return v
    return tuple(v)


def settings(mat):
    keys = ("diffuse_color", "roughness", "metallic", "specular_intensity", "surface_render_method",
            "use_backface_culling", "use_backface_culling_shadow", "use_backface_culling_lightprobe",
            "use_transparency_overlap", "use_screen_refraction", "refraction_depth", "displacement_method",
            "use_thickness_from_shadow", "thickness_mode", "volume_intersection_method",
            "max_vertex_displacement", "preview_render_type", "pass_index")
    return tuple((k, scalar(getattr(mat, k))) for k in keys if hasattr(mat, k))


def signature(mat):
    """Recognize only the reversible, simple shader subset; unknown graphs never match."""
    try:
        t = mat.node_tree
        if (not t or mat.animation_data or t.animation_data or mat.asset_data
                or any(k != CAT_KEY for k in mat.keys()) or len(t.nodes) != 2 or len(t.links) != 1):
            return None
        n = principled(mat)
        if not n or n.mute:
            return None
        link = t.links[0]
        out = link.to_node
        if (out.mute or not link.is_valid or getattr(link, "is_muted", False)
                or link.from_socket.identifier != 'BSDF' or out.target != 'ALL'):
            return None
        return (settings(mat), n.distribution, n.subsurface_method,
                tuple((s.identifier, scalar(s.default_value)) for s in n.inputs if hasattr(s, "default_value")),
                tuple((s.identifier, scalar(s.default_value)) for s in out.inputs if hasattr(s, "default_value")))
    except (AttributeError, TypeError, RuntimeError, ValueError):
        return None


def shader_deltas(a, b):
    n, m = principled(a), principled(b)
    if not (n and m):
        return []
    vals = []
    for name, label in [('Roughness','Roughness'), ('Metallic','Metallic'), ('IOR','IOR'),
                        ('Alpha','Alpha'), ('Transmission Weight','Transmission')]:
        x, y = number(n, name), number(m, name)
        if x is not None and y is not None and x != y:
            vals.append(f"{label} {x:.4g} → {y:.4g}")
    c, d = n.inputs.get('Base Color'), m.inputs.get('Base Color')
    if c and d and not c.is_linked and not d.is_linked and tuple(c.default_value) != tuple(d.default_value):
        vals.append("Base color differs")
    return vals


@dataclass
class Usage:
    applied: set = field(default_factory=set)
    slot_only: set = field(default_factory=set)
    unknown: set = field(default_factory=set)
    other: set = field(default_factory=set)
    groups: set = field(default_factory=set)


def used_indices(data):
    if isinstance(data, bpy.types.Mesh):
        if data.is_editmode:
            import bmesh
            return {p.material_index for p in bmesh.from_edit_mesh(data).faces}
        vals = array('i', [0]) * len(data.polygons)
        if vals:
            data.polygons.foreach_get('material_index', vals)
        return set(vals)
    # Be conservative for curves, text, volumes and hair. We won't label these unused.
    return None


def inventory():
    mats = list(bpy.data.materials)
    used = {m:Usage() for m in mats}
    if not mats:
        return used
    usage_map = bpy.data.user_map(subset=mats)
    polygons = {}
    for ob in bpy.data.objects:
        if not ob.material_slots:
            continue
        data = ob.data
        if data not in polygons:
            polygons[data] = used_indices(data)
        ids = polygons[data]
        for i, slot in enumerate(ob.material_slots):
            if slot.material not in used:
                continue
            u = used[slot.material]
            group = u.unknown if ids is None else u.applied if i in ids else u.slot_only
            group.add(ob)
    # Map ID-level references (including nodes and modifier settings) independent of face usage.
    for mat, u in used.items():
        u.slot_only.difference_update(u.applied)
        effective = u.applied | u.slot_only | u.unknown
        object_data = {ob.data for ob in effective}
        for owner in usage_map.get(mat, ()):
            if getattr(owner, 'bl_idname', '') == 'GeometryNodeTree':
                u.groups.add(owner.name_full)
            elif isinstance(owner, bpy.types.Object):
                # Compare explicit slot references with all ID references on the object.
                slots = sum(s.link == 'OBJECT' and s.material == mat for s in owner.material_slots)
                if owner.user_of_id(mat) > slots or owner not in effective:
                    u.other.add(owner.name_full)
            elif isinstance(owner, bpy.types.Mesh) or hasattr(owner, "materials"):
                # A hidden data slot can still be a real retained datablock reference.
                if owner not in object_data:
                    u.other.add(owner.name_full)
            else:
                u.other.add(owner.name_full)
    return used


def sorted_ids(items):
    return sorted(items, key=lambda x: (x.name_full.casefold(), x.as_pointer()))


def purge_ok(m):
    return (m and not protected(m) and m.users == 0 and
            not getattr(m, 'is_runtime_data', False) and not getattr(m, 'is_evaluated', False))


@dataclass
class Plan:
    # (object, slot index, link mode before, expected source, write mode)
    changes: list = field(default_factory=list)
    skipped: set = field(default_factory=set)
    retained: set = field(default_factory=set)

    @property
    def targets(self):
        return {x[0] for x in self.changes}

    def key(self):
        return (tuple((o.as_pointer(),i,l,s.as_pointer(),w) for o,i,l,s,w in self.changes),
                tuple(sorted(self.skipped)), tuple(sorted(self.retained)))


def plan(context, sources, target, scope):
    if target is None or not {'material','link'}.issubset(bpy.types.MaterialSlot.bl_rna.properties.keys()):
        raise RuntimeError("The material slot API is not supported by this Blender build.")
    if context.mode != 'OBJECT':
        raise RuntimeError("Switch to Object Mode to replace materials.")
    src = set(sources) - {target}
    all_objects = list(bpy.data.objects)
    selected = set(context.selected_objects or ())
    wanted = set(all_objects) if scope == 'FILE' else selected
    by_data = defaultdict(list)
    for ob in all_objects:
        if ob.data and ob.material_slots:
            by_data[ob.data].append(ob)

    p = Plan()
    shared_safe = {}
    for ob in sorted_ids(wanted):
        for i, slot in enumerate(ob.material_slots):
            if slot.material not in src:
                continue
            if not edit_ok(ob):
                p.skipped.add(ob.name_full)
                continue
            link = slot.link
            if link == 'OBJECT':
                write = 'OBJECT'
            else:
                # A DATA write must not change any outside or read-only object's effective slot.
                k = (ob.data,i)
                if k not in shared_safe:
                    shared_safe[k] = edit_ok(ob.data) and all(
                        (x in wanted and edit_ok(x)) or len(x.material_slots) <= i
                        or x.material_slots[i].link == 'OBJECT' for x in by_data[ob.data])
                if shared_safe[k]:
                    write = 'DATA'
                elif edit_ok(ob.data):
                    write = 'ISOLATE'
                else:
                    p.skipped.add(ob.name_full)
                    continue
            p.changes.append((ob, i, link, slot.material, write))
    # Node trees, drivers and other ID references aren't rewritten by this operator.
    use_map = bpy.data.user_map(subset=list(src)) if src else {}
    for m in src:
        for owner in use_map.get(m, ()):
            if isinstance(owner, bpy.types.Object):
                own_slots = sum(s.link == 'OBJECT' and s.material == m for s in owner.material_slots)
                if owner.user_of_id(m) > own_slots:
                    p.retained.add(owner.name_full)
            elif not hasattr(owner, "materials"):
                p.retained.add(owner.name_full)
    return p


def apply(p, target):
    by_source = target if isinstance(target, dict) else None
    completed = []
    data_done = set()
    try:
        for ob, i, old_link, orig, write in p.changes:
            slot = ob.material_slots[i]
            key = (ob.data, i)
            if write == 'DATA' and key in data_done:
                continue
            if slot.link != old_link or slot.material != orig or slot.is_property_readonly("material"):
                raise RuntimeError(f"Cannot edit slot: {ob.name_full} / {i+1}")
            if write == 'ISOLATE' and slot.is_property_readonly("link"):
                raise RuntimeError(f"Cannot isolate slot: {ob.name_full} / {i+1}")
            completed.append((ob,i,old_link,orig))
            if write == 'ISOLATE':
                slot.link = 'OBJECT'
            dest = by_source[orig] if by_source is not None else target
            slot.material = dest
            if slot.material != dest:
                raise RuntimeError(f"Slot was not replaced: {ob.name_full} / {i+1}")
            if write == 'DATA':
                data_done.add(key)
    except Exception as err:
        rollback_errors = []
        for ob, i, old_link, orig in reversed(completed):
            try:
                s = ob.material_slots[i]
                if s.link != old_link:
                    # Release the temporary object override before restoring its link.
                    if s.link == 'OBJECT' and old_link == 'DATA':
                        s.material = None
                    s.link = old_link
                if s.material != orig:
                    s.material = orig
                if s.material != orig or s.link != old_link:
                    rollback_errors.append(ob.name_full)
            except Exception:
                rollback_errors.append(ob.name_full)
        if rollback_errors:
            raise RuntimeError("Rollback incomplete. Check with Ctrl+Z: " + ', '.join(rollback_errors[:4])) from err
        raise RuntimeError(str(err)) from err


# Name-based remapping is deliberately separate from shader equality.
NUMBER_SUFFIX = re.compile(r"\.[0-9]{3}$")


def numbered_mapping(candidates):
    local = {m.name:m for m in bpy.data.materials if edit_ok(m)}
    archived = defaultdict(list)
    for m in local.values():
        old = m.get('swbaek_cmf_original_name','')
        if isinstance(old,str) and old:
            archived[old].append(m)
    mapping, missing, blocked = {}, set(), set()
    for src in candidates:
        if not src or not NUMBER_SUFFIX.search(src.name):
            continue
        if not edit_ok(src) or src.asset_data:
            blocked.add(src.name_full)
            continue
        name = src.name
        while NUMBER_SUFFIX.search(name):
            name = NUMBER_SUFFIX.sub('', name)
        root = local.get(name)
        if root is None and len(archived.get(name,()))==1:
            root=archived[name][0]
            # Never target another numbered source via historical metadata.
            if root==src or NUMBER_SUFFIX.search(root.name):
                root=None
        if root is None:
            missing.add(src.name_full)
            continue
        mapping[src] = root
    return mapping, missing, blocked


def name_plan(context, candidates, scope):
    mapping, missing, blocked = numbered_mapping(candidates)
    if not mapping:
        return Plan(), mapping, missing, blocked
    return plan(context, mapping, next(iter(mapping.values())), scope), mapping, missing, blocked


def set_keep_candidates(candidates, value):
    return [m for m in sorted_ids(set(candidates))
            if edit_ok(m) and not m.asset_data and not m.is_property_readonly('use_fake_user')
            and bool(m.use_fake_user) != value]


def apply_keep(mats, value):
    written = []
    try:
        for mat in mats:
            # Confirm all edits went through before returning.
            written.append(mat)
            mat.use_fake_user = value
            if bool(mat.use_fake_user) != value:
                raise RuntimeError(f'Could not change protection: {mat.name_full}')
    except (TypeError, AttributeError, RuntimeError) as exc:
        for mat in reversed(written):
            mat.use_fake_user = not value
        raise RuntimeError(str(exc)) from exc
    return len(written)


def delete_merged(plan_result):
    # Never purge by name or clear the original's protection automatically.
    replaced = {change[3] for change in plan_result.changes}
    removed, failed = 0, []
    for m in sorted_ids(replaced):
        if not purge_ok(m):
            continue
        name = m.name_full
        try:
            bpy.data.materials.remove(m, do_unlink=False)
            removed += 1
        except (RuntimeError, AttributeError, TypeError, ReferenceError):
            failed.append(name)
    return removed, len(replaced)-removed, failed

CODE_VERSION = (1, 0, 0)


@dataclass
class Locations:
    mesh_faces: set = field(default_factory=set)
    slots_only: set = field(default_factory=set)
    nonmesh: set = field(default_factory=set)
    node_objects: set = field(default_factory=set)
    instance_objects: set = field(default_factory=set)
    non_object: set = field(default_factory=set)
    scenes: dict = field(default_factory=dict)
    owners: set = field(default_factory=set)

    @property
    def objects(self):
        return self.applied_objects | self.slots_only

    @property
    def applied_objects(self):
        return self.mesh_faces | self.nonmesh | self.node_objects | self.instance_objects

    @property
    def without_scene(self):
        in_scenes = set().union(*self.scenes.values())
        return self.applied_objects - in_scenes

    def label(self, ob):
        if ob in self.mesh_faces:
            return 'Mesh faces'
        if ob in self.node_objects:
            return 'Node / modifier reference'
        if ob in self.instance_objects:
            return 'Collection instance'
        if ob in self.nonmesh:
            return 'Non-mesh slot'
        return 'Slot only'


def find_locations(mat):
    if mat is None:
        return Locations()
    index = bpy.data.user_map()
    result = Locations(owners=set(index.get(mat, ())))
    polygon_cache = {}
    for ob in bpy.data.objects:
        slots = {i for i,s in enumerate(ob.material_slots) if s.material == mat}
        if not slots:
            continue
        data = ob.data
        if data not in polygon_cache:
            polygon_cache[data] = used_indices(data)
        ids = polygon_cache[data]
        group = result.nonmesh if ids is None else result.mesh_faces if ids & slots else result.slots_only
        group.add(ob)

    def node_tree(owner):
        return isinstance(owner, bpy.types.NodeTree)

    stack = [x for x in result.owners if node_tree(x)]
    seen = set()
    while stack:
        owner = stack.pop()
        if owner in seen:
            continue
        seen.add(owner)
        result.non_object.add(owner.name_full)
        for parent in index.get(owner, ()):
            if node_tree(parent):
                stack.append(parent)
            elif isinstance(parent, bpy.types.Object):
                result.node_objects.add(parent)
            else:
                result.non_object.add(parent.name_full)

    for owner in result.owners:
        if isinstance(owner, bpy.types.Object):
            object_slots = sum(s.link=='OBJECT' and s.material==mat for s in owner.material_slots)
            if owner.user_of_id(mat) > object_slots:
                result.node_objects.add(owner)
        elif not node_tree(owner) and not hasattr(owner,'materials'):
            result.non_object.add(owner.name_full)
    tracked_data = {ob.data for ob in result.objects}
    for owner in result.owners:
        if hasattr(owner,'materials') and owner not in tracked_data:
            result.non_object.add(owner.name_full)

    # Scene.objects excludes objects only shown through instanced collections.
    # Surface the selectable instancer instead of pretending its linked child
    # can be selected individually in the view layer.
    directly_used=result.applied_objects
    inst_cache={}
    def instance_has_use(collection, visiting):
        if collection in inst_cache:
            return inst_cache[collection]
        if collection in visiting:
            return False
        visiting.add(collection)
        hit=any(ob in directly_used or
                (ob.instance_type=='COLLECTION' and ob.instance_collection and
                 instance_has_use(ob.instance_collection,visiting))
                for ob in collection.all_objects)
        visiting.discard(collection)
        inst_cache[collection]=hit
        return hit
    for scene in bpy.data.scenes:
        hit=set()
        for ob in scene.objects:
            if ob in directly_used:
                hit.add(ob)
            elif (ob.instance_type=='COLLECTION' and ob.instance_collection and
                    instance_has_use(ob.instance_collection,set())):
                result.instance_objects.add(ob)
                hit.add(ob)
        if hit:
            result.scenes[scene]=hit
    return result


def break_links_key(mat, result):
    return (mat.session_uid, mat.name_full, mat.users, bool(mat.asset_data),
            bool(mat.use_fake_user), bool(mat.use_extra_user),
            tuple(sorted(o.as_pointer() for o in result.owners)),
            tuple(sorted((sc.as_pointer(),tuple(sorted(o.as_pointer() for o in obs)))
                         for sc, obs in result.scenes.items())))


def assert_deletable(mat, result):
    if not edit_ok(mat) or getattr(mat,'is_runtime_data',False) or getattr(mat,'is_evaluated',False):
        raise RuntimeError("Only editable materials in this file can be deleted.")
    if any(not edit_ok(o) for o in result.owners):
        raise RuntimeError("A linked or read-only data-block still references this material.")


def remove_material(mat, expected):
    result = find_locations(mat)
    assert_deletable(mat,result)
    if expected != break_links_key(mat,result):
        raise RuntimeError("Material or usage changed. Open a fresh deletion preview.")
    bpy.data.materials.remove(mat, do_unlink=True)


def layer_candidates(scene, preferred, matches):
    def selectable(layer):
        items = []
        for ob in sorted_ids(matches):
            if (layer.objects.get(ob.name)==ob and not ob.hide_select
                    and ob.visible_get(view_layer=layer)):
                items.append(ob)
        return items
    ranked = [(layer,selectable(layer)) for layer in scene.view_layers]
    if not ranked:
        return None,[]
    return max(ranked,key=lambda x:(len(x[1]), x[0]==preferred))


def jump_to_usage(context, scene, matches):
    window = context.window
    if window is None or context.mode!='OBJECT':
        raise RuntimeError("Switch to Object Mode in a 3D Viewport first.")
    if window.scene != scene:
        window.scene = scene
    preferred = window.view_layer
    layer, selected = layer_candidates(scene,preferred,matches)
    if layer is None:
        return [],""
    if window.view_layer != layer:
        window.view_layer = layer
    if selected:
        # Don't change collection exclusions, object visibility, or unrelated selection
        # if none of the matches can be selected.
        for ob in layer.objects:
            if ob.select_get(view_layer=layer):
                ob.select_set(False,view_layer=layer)
        for ob in selected:
            ob.select_set(True,view_layer=layer)
        layer.objects.active=selected[0]
    return selected,layer.name


@dataclass
class GlobalNumbered:
    mapping: dict = field(default_factory=dict)
    owners: dict = field(default_factory=dict)
    indirect: set = field(default_factory=set)
    missing: set = field(default_factory=set)
    blocked: dict = field(default_factory=dict)
    unused: set = field(default_factory=set)

    def key(self):
        return (tuple(sorted((a.session_uid,a.name_full,a.users,b.session_uid,b.name_full,
                     tuple(sorted((u.session_uid,u.name_full,u.user_of_id(a)) for u in self.owners[a])))
                     for a,b in self.mapping.items())),tuple(sorted(self.missing)),
                tuple(sorted(self.blocked.items())),tuple(sorted(self.unused)))


def global_numbered(candidates):
    p = GlobalNumbered()
    mapping,p.missing,blocked = numbered_mapping(candidates)
    p.blocked.update((n,'asset or read-only source') for n in blocked)
    index = bpy.data.user_map(subset=list(mapping)) if mapping else {}
    for src,dst in mapping.items():
        owners = set(index.get(src,()))
        if src.use_extra_user:
            p.blocked[src.name_full] = 'Blender-managed retention'
        elif any(not edit_ok(o) or getattr(o,'is_runtime_data',False) for o in owners):
            p.blocked[src.name_full] = 'a linked or read-only reference'
        elif dst in owners:
            p.blocked[src.name_full] = 'the destination itself references the source'
        elif not owners:
            if src.users > int(src.use_fake_user):
                p.blocked[src.name_full] = 'users could not be verified'
            else:
                p.unused.add(src.name_full)
        elif sum(o.user_of_id(src) for o in owners) < src.users-int(src.use_fake_user):
            p.blocked[src.name_full] = 'some users could not be verified'
        else:
            p.mapping[src]=dst
            p.owners[src]=owners
            for o in owners:
                if isinstance(o,bpy.types.Object):
                    own_slots=sum(s.link=='OBJECT' and s.material==src for s in o.material_slots)
                    if o.user_of_id(src)>own_slots:
                        p.indirect.add(o)
                elif not hasattr(o,'materials'):
                    p.indirect.add(o)
    return p


def apply_global_numbered(p,delete_originals):
    finished=[]
    issues=[]
    for src in sorted_ids(p.mapping):
        dst=p.mapping[src]
        name=src.name_full
        try:
            keep_fake=src.use_fake_user
            src.user_remap(dst)
            finished.append(src)
            if keep_fake and not src.use_fake_user:
                src.use_fake_user=True
        except (RuntimeError,AttributeError,TypeError,ReferenceError) as err:
            issues.append(f'{name}: {err}')
    removed=0
    if finished:
        users=bpy.data.user_map(subset=finished)
        for src in finished:
            name=src.name_full
            try:
                owners=users.get(src,())
                if owners:
                    issues.append(f'{name}: some references remain')
                if delete_originals and not owners and purge_ok(src):
                    bpy.data.materials.remove(src,do_unlink=False)
                    removed+=1
            except (RuntimeError,AttributeError,TypeError,ReferenceError) as err:
                issues.append(f'{name}: {err}')
    return len(finished),removed,issues


DASH_NUMBER_SUFFIX = re.compile(r"[ \t]+-[ \t]+([0-9]{1,3})$")
GRADE_NUMBERS = {'304','316','410','420','430'}


def existing_numbered_families():
    # Resolve names by IDs, never by display/truncated text.
    local={}
    archived=defaultdict(list)
    library=defaultdict(list)
    for m in bpy.data.materials:
        if edit_ok(m):
            local[m.name]=m
            original=m.get('swbaek_cmf_original_name','')
            if isinstance(original,str) and original:
                archived[original].append(m)
        elif m.library:
            library[(m.library,m.name)].append(m)
    return local,archived,library


def numbered_family(mat,index):
    local,archived,library=index
    def base(stem):
        candidate=local.get(stem)
        if candidate and candidate!=mat:
            return candidate
        candidates=[x for x in archived.get(stem,()) if x!=mat and
                    not NUMBER_SUFFIX.search(x.name) and not DASH_NUMBER_SUFFIX.search(x.name)]
        if len(candidates)==1:
            return candidates[0]
        candidates=[x for x in library.get((mat.library,stem),()) if x!=mat]
        return candidates[0] if len(candidates)==1 else None

    def parse(label):
        if not isinstance(label,str):
            return None,None
        dot=bool(NUMBER_SUFFIX.search(label))
        stem=label
        while NUMBER_SUFFIX.search(stem):
            stem=NUMBER_SUFFIX.sub('',stem)
        if not stem:
            return None,None
        # A dash-number is ambiguous without its base. Don't manufacture a base
        # from dash IDs, and leave common stainless steel grades intact.
        m=DASH_NUMBER_SUFFIX.search(stem)
        if m:
            root=stem[:m.start()].rstrip()
            grade=m[1] in GRADE_NUMBERS and re.search(r'(?i)(stainless|steel|sus)',root)
            target=base(root) if root and not grade else None
            if target:
                return root,target
        return (stem,base(stem)) if dot else (None,None)

    known=parse(mat.name)
    if known[0]:
        return known
    historical=parse(mat.get('swbaek_cmf_original_name',''))
    return historical if historical[0]!=mat.name else (None,None)


def force_groups(mats):
    index=existing_numbered_families()
    groups=defaultdict(list)
    mapping,promote={},{}
    for m in sorted_ids(mats):
        if not edit_ok(m) and not m.library:
            continue
        stem,target=numbered_family(m,index)
        if target is not None:
            mapping[m]=target
        elif stem:
            groups[stem].append(m)
    for stem,items in groups.items():
        root=next((m for m in items if edit_ok(m)),None)
        if root is not None:
            promote[root]=stem
            mapping.update((m,root) for m in items if m!=root)
    # Flatten to a surviving final target. In particular an archived base that
    # now carries another duplicate name must not be removed before its users.
    for source in list(mapping):
        target=mapping[source]
        seen={source}
        while target in mapping and target not in seen:
            seen.add(target)
            target=mapping[target]
        if target in seen:
            mapping.pop(source,None)
        else:
            mapping[source]=target
    return mapping,promote


@dataclass
class ForcePlan:
    action: str
    chosen: list
    blocked: dict = field(default_factory=dict)
    targets: list = field(default_factory=list)
    owners: dict = field(default_factory=dict)
    mapping: dict = field(default_factory=dict)
    promote: dict = field(default_factory=dict)
    linked: dict = field(default_factory=dict)

    def key(self):
        def identity(m):
            return m.session_uid,m.name_full,m.users,bool(m.asset_data),bool(m.use_fake_user)
        return (self.action,tuple(identity(m) for m in self.chosen),
                tuple((identity(m),tuple(sorted((u.session_uid,u.user_of_id(m),edit_ok(u))
                         for u in self.owners.get(m,())))) for m in self.targets),
                tuple(sorted((identity(a),identity(b)) for a,b in self.mapping.items())),
                tuple(sorted((identity(a),b) for a,b in self.promote.items())),
                tuple(sorted(self.blocked.items())))


def force_plan(mats,action,target=None):
    p=ForcePlan(action,sorted_ids(set(mats)))
    editable=[]
    for m in p.chosen:
        if edit_ok(m) and not m.is_runtime_data and not m.is_evaluated:
            editable.append(m)
        elif m.library and not m.is_runtime_data and not m.is_evaluated and action in {'UNLOCK','MERGE','REPLACE'}:
            if action=='UNLOCK':
                p.linked[m]=None
            else:
                editable.append(m)
        else:
            p.blocked[m.name_full]='linked or read-only'
    if action=='UNLOCK':
        for m in editable:
            if (m.asset_data or m.use_fake_user) and not m.is_property_readonly('use_fake_user'):
                p.targets.append(m)
            elif m.use_extra_user:
                p.blocked[m.name_full]='Blender-managed retention, not Fake User'
        return p
    if action=='MERGE':
        p.mapping,p.promote=force_groups(editable)
        for m in editable:
            if m.library and NUMBER_SUFFIX.search(m.name) and m not in p.mapping:
                p.blocked[m.name_full]='no unambiguous base material; click a destination and use Replace'
        editable=list(p.mapping)
    elif action=='REPLACE':
        if target is None or target.is_runtime_data or target.is_evaluated:
            raise RuntimeError('Click a persistent material to use as destination')
        editable=[m for m in editable if m!=target]
        p.mapping={m:target for m in editable}
    index=bpy.data.user_map(subset=editable) if editable else {}
    for m in editable:
        owners=set(index.get(m,()))
        p.owners[m]=owners
        if p.mapping.get(m) in owners:
            p.blocked[m.name_full]='destination references its source'
        elif m.library or any(not edit_ok(o) or o.is_runtime_data for o in owners):
            if action in {'MERGE','REPLACE'}:
                p.linked[m]=p.mapping[m]
            else:
                p.blocked[m.name_full]='linked or read-only data uses this material'
        elif action in {'MERGE','REPLACE'} and (m.use_extra_user or
                sum(o.user_of_id(m) for o in owners)<m.users-int(m.use_fake_user)):
            p.linked[m]=p.mapping[m]
        else:
            p.targets.append(m)
    p.mapping={m:p.mapping[m] for m in p.targets if m in p.mapping}
    return p


def set_free(m):
    if m.asset_data:
        m.asset_clear()
    if m.use_fake_user:
        m.use_fake_user=False
    if m.asset_data or m.use_fake_user:
        raise RuntimeError('Asset / Fake User protection could not be removed')


def force_apply(p, delete_originals):
    affected=deleted=0
    errors=[]
    for m in p.targets:
        name=m.name_full
        try:
            if p.action=='UNLOCK':
                set_free(m)
            elif p.action=='DELETE':
                bpy.data.materials.remove(m,do_unlink=True)
                deleted+=1
            else:
                dst=p.mapping[m]
                m.user_remap(dst)
                if delete_originals:
                    set_free(m)
                    if purge_ok(m):
                        bpy.data.materials.remove(m,do_unlink=False)
                        deleted+=1
                    else:
                        errors.append(f'{name}: remapped but still has a user')
            affected+=1
        except (RuntimeError,TypeError,AttributeError,ValueError,ReferenceError) as ex:
            errors.append(f'{name}: {ex}')
    for m,stem in p.promote.items():
        try:
            m.name=stem
            affected+=1
        except (RuntimeError,TypeError,ValueError,ReferenceError) as ex:
            errors.append(f'{stem}: {ex}')
    return affected,deleted,errors

def clean_unused_mesh_slots():
    """Remove unassigned slots; validate trailing slots on eligible indexed GN meshes."""
    import hashlib

    visited = set()
    stack = [ob for scene in bpy.data.scenes for ob in scene.objects]
    while stack:
        ob = stack.pop()
        if ob in visited:
            continue
        visited.add(ob)
        if ob.instance_type=='COLLECTION' and ob.instance_collection:
            stack.extend(ob.instance_collection.all_objects)

    indexed_nodes={'GeometryNodeInputMaterialIndex','GeometryNodeSetMaterialIndex'}
    dynamic_nodes={'GeometryNodeInputSceneTime','GeometryNodeIsViewport',
                   'GeometryNodeSimulationInput','GeometryNodeSimulationOutput','GeometryNodeBake'}
    scans={}
    def features(tree):
        if not tree:
            return set()
        if tree in scans:
            return scans[tree]
        out=set()
        scans[tree]=out
        for n in tree.nodes:
            out.add(n.bl_idname)
            out.update(features(getattr(n,'node_tree',None)))
        if tree.animation_data:
            out.add('AnimatedNodeTree')
        return out

    def protection(obj):
        trial=False
        for m in obj.modifiers:
            if ((m.type in {'SOLIDIFY','WIREFRAME'} and
                 (getattr(m,'material_offset',0) or getattr(m,'material_offset_rim',0))) or
                (m.type=='BEVEL' and m.material>=0) or
                (m.type=='ARRAY' and (m.start_cap or m.end_cap))):
                return 'skip'
            if m.type=='NODES' and features(m.node_group)&indexed_nodes:
                trial=True
        if not trial:
            return 'normal'
        if obj.animation_data:
            return 'skip'
        for m in obj.modifiers:
            if not m.show_viewport and not m.show_render:
                continue
            if m.show_viewport != m.show_render or m.type in {
                'MULTIRES','PARTICLE_SYSTEM','CLOTH','FLUID','DYNAMIC_PAINT','SOFT_BODY'
            }:
                return 'skip'
            if m.type=='SUBSURF' and (m.levels!=m.render_levels or getattr(getattr(obj,'cycles',None),'use_adaptive_subdivision',False)):
                return 'skip'
            if m.type=='NODES' and features(m.node_group)&(dynamic_nodes|{'AnimatedNodeTree'}):
                return 'skip'
        return 'trial'

    def layers(owners):
        pairs=[]
        for o in owners:
            matches=[(vl,o) for s in o.users_scene for vl in s.view_layers if vl.objects.get(o.name)==o]
            if not matches:
                return []
            pairs.extend(matches)
        return pairs

    fail=(RuntimeError,TypeError,AttributeError,ValueError,ReferenceError)
    def indices(data):
        buffer=array('i',[0])*len(data.polygons)
        data.polygons.foreach_get('material_index',buffer)
        return buffer

    def evaluated(pairs):
        signatures=[]
        current=None
        for vl,o in pairs:
            if current!=vl:
                graph=vl.depsgraph
                graph.update()
                current=vl
            obj=o.evaluated_get(graph)
            if not obj.is_evaluated or obj.type!='MESH':
                raise RuntimeError('Geometry Nodes output could not be verified')
            data=obj.data
            if len(data.polygons)>1000000:
                raise RuntimeError('Geometry Nodes output too large for the slot check')
            ids=indices(data)
            def id_token(m):
                if not m:
                    return 0
                orig=m.original or m
                lib=orig.library
                tag=(lib.filepath if lib else '')+'\0'+orig.name
                return int.from_bytes(hashlib.blake2b(tag.encode('utf8'),digest_size=8).digest(),'little')
            vals=[id_token(s.material) for s in obj.material_slots]
            dv=[id_token(m) for m in data.materials]
            h=hashlib.blake2b(digest_size=16)
            h.update(array('Q',(vals[i] if 0<=i<len(vals) else 0 for i in ids)))
            h.update(array('Q',(dv[i] if 0<=i<len(dv) else 0 for i in ids)))
            signatures.append((len(data.vertices),len(data.edges),len(ids),h.digest()))
        return signatures

    def apply_object_slots(snapshots, omitted):
        for o,(snapshot,active) in snapshots.items():
            kept=[x for x in snapshot if x[0] not in omitted]
            for j,(_,link,mat) in enumerate(kept):
                slot=o.material_slots[j]
                if slot.link!=link:
                    slot.link=link
                if link=='OBJECT' and slot.material!=mat:
                    slot.material=mat
            o.active_material_index=min(sum(i<active for i,_,_ in kept),max(len(kept)-1,0))

    meshes={o.data for o in visited if o.type=='MESH' and o.data and len(o.data.materials)}
    users=bpy.data.user_map(subset=meshes) if meshes else {}
    slots=objects=skipped=0
    details=[]
    for mesh in sorted_ids(meshes):
        count=len(mesh.materials)
        face_indices=indices(mesh)
        used=set(face_indices)
        drop=[i for i in range(count-1,-1,-1) if i not in used]
        if not drop:
            continue
        owners=[o for o in users.get(mesh,()) if isinstance(o,bpy.types.Object) and o.data==mesh]
        if not edit_ok(mesh) or mesh.is_editmode or any(not edit_ok(o) or o.mode!='OBJECT' for o in owners):
            skipped+=1
            details.append(f'{mesh.name_full}: linked or in Edit Mode')
            continue
        protections={protection(o) for o in owners}
        if 'skip' in protections or (not used and any(o.modifiers for o in owners)):
            skipped+=1
            details.append(f'{mesh.name_full}: modifier can depend on slot positions')
            continue
        trial='trial' in protections
        pairs=[]
        if trial:
            # Never shift a used numerical slot ID on an index-aware modifier stack.
            drop=[i for i in drop if i>max(used,default=-1)]
            pairs=layers(owners)
            if not drop or not pairs:
                skipped+=1
                details.append(f'{mesh.name_full}: no trailing slots could be verified')
                continue
            try:
                old_eval=evaluated(pairs)
            except fail as ex:
                skipped+=1
                details.append(f'{mesh.name_full}: {ex}')
                continue
        data_slots=list(mesh.materials)
        snapshots={o: ([(i,o.material_slots[i].link,o.material_slots[i].material)
                          for i in range(count)],o.active_material_index)
                   for o in owners if len(o.material_slots)==count}
        popped=set()
        try:
            for i in drop:
                mesh.materials.pop(index=i)
                popped.add(i)
            apply_object_slots(snapshots,popped)
            if trial:
                mesh.update()
                if old_eval!=evaluated(pairs):
                    raise RuntimeError('modifier output uses the trailing slot(s)')
        except fail as ex:
            skipped+=1
            details.append(f'{mesh.name_full}: {ex}')
            if popped:
                try:
                    mesh.materials.clear()
                    for mat in data_slots:
                        mesh.materials.append(mat)
                    mesh.polygons.foreach_set('material_index',face_indices)
                    apply_object_slots(snapshots,set())
                    mesh.update()
                    for o in owners: o.update_tag(refresh={'DATA'})
                except fail as rollback:
                    raise RuntimeError(f'{mesh.name_full}: restore failed; use Undo ({rollback})') from rollback
            continue
        slots+=len(popped)
        objects+=len(owners)
        if trial and any(i not in used and i not in popped for i in range(count)):
            skipped+=1
            details.append(f'{mesh.name_full}: retained internal slots used as modifier positions')
    return slots,objects,skipped,details


