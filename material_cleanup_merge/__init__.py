# SPDX-License-Identifier: GPL-3.0-or-later
from collections import Counter
from queue import Queue, Empty
from threading import Thread
import os
import re
import secrets
import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, IntProperty,
                       PointerProperty, StringProperty)
from importlib import import_module, invalidate_caches, reload

# Blender can reload the top-level add-on while retaining old helper modules.
_CODE_VERSION = (1, 0, 0)


def _load_current_helper(name):
    invalidate_caches()
    mod = import_module("." + name, __package__)
    if getattr(mod, "CODE_VERSION", None) != _CODE_VERSION:
        mod = reload(mod)
    if getattr(mod, "CODE_VERSION", None) != _CODE_VERSION:
        raise ImportError("Material Cleanup & Merge contains mixed versions. Reinstall its ZIP and restart Blender.")
    return mod


_load_current_helper("classify")
core = _load_current_helper("core")
naming = _load_current_helper("naming")
linked = _load_current_helper("linked")
ai = _load_current_helper("ai_review")

# Stable display groups, independent of the richer material classifier.
GROUPS = [
    ('PLASTIC','Plastic','Rigid plastic, resins and composites'),
    ('METAL','Metal','Metal surfaces and finishes'),
    ('GLASS','Glass & Optics','Glass and optical materials'),
    ('SOFT','Rubber & Foam','Rubber, silicone, foam, and unspecified padding'),
    ('FABRIC','Fabric & Leather','Textiles, velvet, stitching and leather'),
    ('TECH','Electronics & Display','Displays, LEDs, lighting and electronic parts'),
    ('GRAPHICS','Graphics','Logos, decals, icons and printed markings'),
    ('OTHER','Other','Coatings, wood, ceramics, paper, and other materials'),
]
GROUP_LABEL={k:label for k,label,_ in GROUPS}
GROUP_RANK={k:i for i,(k,_,_) in enumerate(GROUPS)}
DETAIL_GROUP={'PLASTIC':'PLASTIC','METAL':'METAL','GLASS':'GLASS','RUBBER':'SOFT','PAD':'SOFT',
              'FABRIC':'FABRIC','DISPLAY':'TECH','ELECTRONICS':'TECH','GRAPHICS':'GRAPHICS'}
GROUP_KEY='swbaek_cmf_display_group'
CATEGORY_FILTER=[('ALL','All Categories','Show every category')]+GROUPS
GROUP_SET=[('AUTO','Reset to Auto','Clear manual category choices and use automatic classification')]+GROUPS

def material_group(m, detail):
    saved=m.get(GROUP_KEY)
    return saved if isinstance(saved,str) and saved in GROUP_LABEL else DETAIL_GROUP.get(detail,'OTHER')

ICON = {'PLASTIC':'MATERIAL', 'METAL':'SHADING_RENDERED', 'GLASS':'SHADING_WIRE',
        'DISPLAY':'RENDER_RESULT', 'RUBBER':'MOD_SOFT', 'FABRIC':'MOD_CLOTH', 'ELECTRONICS':'LIGHT', 'GRAPHICS':'IMAGE_DATA', 'PAD':'MOD_SOFT', 'COATING':'BRUSH_DATA', 'WOOD':'MATERIAL', 'CERAMIC':'MATERIAL',
        'OTHER':'DOT', 'UNKNOWN':'QUESTION','SOFT':'MOD_SOFT','TECH':'LIGHT'}
SNAPSHOT = {}
MATERIALS = {}
SIGNATURES = {}
CMF_KEYMAP_ITEMS = []
DELETE_FOCUS = {}
DELETE_LISTENERS = set()
DELETE_PENDING = set()
DELETE_LISTENER_GENERATION = object()
FIND_RESULTS = {}
RENAME_MSG_OWNER = object()


def arm_material_shortcuts(_self,context):
    if bpy.app.background:
        return
    region=getattr(context,'region',None)
    area=getattr(context,'area',None)
    win=getattr(context,'window',None)
    if (win and area and area.type=='VIEW_3D' and region and region.type=='UI' and
            getattr(region,'active_panel_category',None)=='Material Cleanup'):
        DELETE_FOCUS[win.as_pointer()]=(area.as_pointer(),region.as_pointer())


class CMF_Row(bpy.types.PropertyGroup):
    material_key: StringProperty()
    seen_name: StringProperty()
    @property
    def material(self):
        return lookup(self.material_key)
    checked: BoolProperty(name='Check as source',update=arm_material_shortcuts)
    category: StringProperty()
    group: StringProperty()
    category_reason: StringProperty()
    applied: IntProperty()
    slot_only: IntProperty()
    uncertain: IntProperty()
    references: IntProperty()
    duplicates: IntProperty()
    guarded: BoolProperty()
    zero: BoolProperty()
    numbered: BoolProperty()


def reset_finder_page(self,context):
    self.finder_page=1


class CMF_State(bpy.types.PropertyGroup):
    rows: CollectionProperty(type=CMF_Row)
    index: IntProperty(update=arm_material_shortcuts)
    quick_name_key: StringProperty()
    quick_old_name: StringProperty()
    quick_name: StringProperty(name='New Name')
    quick_show_name: BoolProperty()
    quick_report: StringProperty()
    quick_detail: StringProperty()
    finder_key: StringProperty()
    finder_query: StringProperty(name='Filter by scene or object',update=reset_finder_page,options={'TEXTEDIT_UPDATE'})
    finder_page: IntProperty(name='Page',default=1,min=1)
    finder_status: StringProperty()
    ai_enabled: BoolProperty(name='AI Review',description='Optional review suggestions; no network request until Send to OpenAI')
    ai_open: BoolProperty()
    ready: BoolProperty()
    search: StringProperty(name='Search Materials')
    category_filter: EnumProperty(items=CATEGORY_FILTER,name='Category',default='ALL')
    usage: EnumProperty(name='Usage', items=[
        ('ALL','All','All materials'), ('ONE','Single Object','Assigned to faces on one mesh object'),
        ('ZERO','Unused','Unreferenced materials eligible for removal'),
        ('ZERO_PLUS','0+ (Indirect / Unverified)','No confirmed mesh-face assignments, but there are references or unverified uses'),
        ('SLOT','Slots Only','Present in a slot but not assigned to faces'),
        ('NUMBER','Numbered','Blender numeric copies or dash numbers with a matching base'),
        ('DUP','Identical Candidates','Matches a simple shader in the same category'), ('KEEP','Protected','Asset, retained or linked material'),
        ('REF','Node / Other','Indirect or unverified references'),
        ('REVIEW','Needs Review','Materials with no confident auto category or manual category')], default='ALL')
    delete_merged: BoolProperty(name='Delete Replaced Originals', description='After Merge or Replace, remove only local originals with no remaining references', default=True)


def key(mat):
    return str(mat.session_uid)

def lookup(uid):
    try:
        mat = MATERIALS.get(uid)
        return mat if mat is not None and key(mat) == uid else None
    except ReferenceError:
        return None

def state(context):
    return context.window_manager.swbaek_cmf


def current(s):
    if s.ready and 0 <= s.index < len(s.rows):
        row=s.rows[s.index]
        return row.material if visible(s,row) else None
    return None


def refresh(context):
    s = state(context)
    last = current(s)
    chosen = {r.material for r in s.rows if r.material and r.checked}
    inv = core.inventory()
    sigs = {m:core.signature(m) for m in inv}
    number_index=core.existing_numbered_families()
    SIGNATURES.clear()
    SIGNATURES.update((key(m),sig) for m,sig in sigs.items())
    classified = {m:core.classification(m,usage=inv[m]) for m in inv}
    cats = {m:entry[0] for m,entry in classified.items()}
    groups = Counter((cats[m],x) for m,x in sigs.items() if x is not None)
    group_for={m:material_group(m,cats[m]) for m in inv}
    mats = sorted(inv,key=lambda m:(GROUP_RANK[group_for[m]],m.name_full.casefold()))
    s.rows.clear()
    MATERIALS.clear()
    MATERIALS.update((key(m),m) for m in mats)
    for i, m in enumerate(mats):
        r = s.rows.add()
        r.material_key, r.checked = key(m), m in chosen
        r.seen_name=m.name
        r.category, r.category_reason = classified[m]
        r.group=group_for[m]
        r.numbered=bool(core.numbered_family(m,number_index)[0])
        u = inv[m]
        r.applied = len(u.applied)
        r.slot_only = len(u.slot_only)
        r.uncertain = len(u.unknown)
        r.references = len(u.groups) + len(u.other)
        r.duplicates = max(0, groups.get((cats[m],sigs[m]), 0) - 1)
        r.guarded, r.zero = core.protected(m), bool(core.purge_ok(m))
        if last == m:
            s.index = i
    if last not in inv:
        s.index = 0
    s.ready = True
    SNAPSHOT.clear()
    SNAPSHOT.update(inv)
    return inv


def visible(s, row):
    m = row.material
    if not m or s.category_filter not in ('ALL', row.group):
        return False
    search_text = ' '.join((m.name_full, str(m.get(naming.ARCHIVE,'')), str(m.get(naming.SOURCE,''))))
    if s.search.strip().casefold() not in search_text.casefold():
        return False
    return {
        'ALL':True, 'ONE':row.applied == 1 and row.uncertain == 0, 'ZERO':row.zero,
        'ZERO_PLUS':row.applied == 0 and bool(row.references or row.uncertain),
        'SLOT':row.slot_only > 0 and not (row.applied or row.uncertain or row.references),
        'NUMBER':row.numbered,
        'DUP':row.duplicates > 0, 'KEEP':row.guarded, 'REF':bool(row.references or row.uncertain),
        'REVIEW':row.category=='UNKNOWN' and m.get(GROUP_KEY) not in tuple(GROUP_LABEL)
    }[s.usage]


class CMF_UL_materials(bpy.types.UIList):
    def filter_items(self, context, data, propname):
        return [self.bitflag_filter_item if visible(data, it) else 0 for it in getattr(data, propname)], []

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index=0):
        m = item.material
        if m is None:
            layout.label(text='Missing material')
            return
        layout.context_pointer_set('swbaek_cmf_row',item)
        row = layout.row(align=True)
        row.prop(item, 'checked', text='')
        c = row.row(align=True)
        c.label(text=m.name, icon=ICON.get('UNKNOWN' if item.category=='UNKNOWN' and not m.get(GROUP_KEY) else item.group,'MATERIAL'))
        if item.guarded:
            row.label(text='', icon='LOCKED')
        if m.get(GROUP_KEY) or m.get(core.CAT_KEY):
            row.label(text='',icon='PINNED')
        row.label(text=str(item.applied) + ('+' if item.uncertain or item.references else '') , icon='OBJECT_DATA')


class CMF_OT_scan(bpy.types.Operator):
    bl_idname = 'swbaek_cmf.scan'
    bl_label = 'Scan / Refresh Materials'
    bl_description = 'Scan all object slots and material references in this file'

    def execute(self, context):
        try:
            inv = refresh(context)
        except (AttributeError, TypeError, RuntimeError, ReferenceError) as ex:
            self.report({'ERROR'}, f'Scan failed: {ex}')
            return {'CANCELLED'}
        self.report({'INFO'}, f'Scanned {len(inv)} materials')
        return {'FINISHED'}


def update_material_rows(s, materials, names_changed=False):
    # Metadata edits don't change object users. Reclassify edited rows only.
    changes={key(m):(*core.classification(m,usage=SNAPSHOT.get(m)),m) for m in materials}
    for row in s.rows:
        if row.material_key in changes:
            row.category,row.category_reason,m=changes[row.material_key]
            row.group=material_group(m,row.category)
            row.seen_name=m.name
    if names_changed:
        index=core.existing_numbered_families()
        for row in s.rows:
            if row.material:
                row.numbered=bool(core.numbered_family(row.material,index)[0])
    keys={}
    counts=Counter()
    for row in s.rows:
        sig=SIGNATURES.get(row.material_key)
        if sig is not None:
            k=(row.category,sig)
            keys[row.material_key]=k
            counts[k]+=1
    for row in s.rows:
        k=keys.get(row.material_key)
        row.duplicates=max(0,counts[k]-1) if k is not None else 0


def update_material_row(s,m):
    update_material_rows(s,[m],names_changed=True)


def category_subjects(s, fallback):
    checked=[r.material for r in s.rows if r.checked and r.material]
    return checked or ([fallback] if fallback else [])


def refresh_external_names():
    # Only reclassify renamed scanned rows; don't scan objects/mesh slots.
    any_change=False
    for wm in bpy.data.window_managers:
        if not hasattr(wm,'swbaek_cmf'):
            continue
        s=wm.swbaek_cmf
        if not s.ready:
            continue
        changed=[]
        for row in s.rows:
            m=row.material
            if m and m.name!=row.seen_name:
                changed.append(m)
        if changed:
            update_material_rows(s,changed,names_changed=True)
            any_change=True
    if any_change:
        tag_finder_redraw(bpy.context)


def watch_material_names():
    bpy.msgbus.clear_by_owner(RENAME_MSG_OWNER)
    for type_ in (bpy.types.Material,bpy.types.ID):
        bpy.msgbus.subscribe_rna(key=(type_,'name'),owner=RENAME_MSG_OWNER,
                                args=(),notify=refresh_external_names,options={'PERSISTENT'})


@bpy.app.handlers.persistent
def restore_name_watch(*_args):
    watch_material_names()


class CMF_OT_category(bpy.types.Operator):
    bl_idname='swbaek_cmf.set_category'
    bl_label='Move to Category'
    bl_description='Change the category of the listed material(s). Names and shaders stay unchanged'
    bl_options={'UNDO'}
    value: EnumProperty(name='Category',items=GROUP_SET)
    material_key: StringProperty(options={'HIDDEN','SKIP_SAVE'})
    material_keys: StringProperty(options={'HIDDEN','SKIP_SAVE'})

    def execute(self,context):
        s=state(context)
        if self.material_keys:
            ids=self.material_keys.split(',')
            mats=list(dict.fromkeys(m for uid in ids if (m:=lookup(uid))))
        elif self.material_key:
            m=lookup(self.material_key)
            mats=[m] if m else []
        else:
            mats=category_subjects(s,current(s))
        if not mats:
            self.report({'INFO'},'Check or click a material first.')
            return {'CANCELLED'}
        changed=[]
        skipped=0
        for m in mats:
            if not core.edit_ok(m):
                skipped+=1
                continue
            try:
                if self.value=='AUTO':
                    dirty=False
                    for tag in (GROUP_KEY,core.CAT_KEY):
                        if tag in m:
                            del m[tag]
                            dirty=True
                    if dirty:
                        changed.append(m)
                elif m.get(GROUP_KEY)!=self.value:
                    m[GROUP_KEY]=self.value
                    changed.append(m)
            except (RuntimeError,AttributeError,TypeError,ValueError):
                skipped+=1
        if changed:
            update_material_rows(s,changed)
        label=GROUP_LABEL.get(self.value,'Auto')
        s.quick_report=f'{len(changed)} to {label}' if self.value!='AUTO' else f'{len(changed)} reset to Auto'
        if skipped:
            s.quick_report+=f' | {skipped} skipped'
        s.quick_detail='Linked or non-editable materials were not changed.' if skipped else ''
        self.report({'INFO'},s.quick_report)
        return {'FINISHED'} if changed else {'CANCELLED'}


class CMF_OT_batch(bpy.types.Operator):
    bl_idname = 'swbaek_cmf.batch'
    bl_label = 'Check Materials'
    action: EnumProperty(items=[('SAME','Check Identical Sources','Check matching materials'), ('VISIBLE','Check Visible','Add all visible rows to the checked set'),
                                ('CLEAR','Clear All Checks','Clear checks, including hidden rows')])

    @classmethod
    def description(cls,context,properties):
        return {'VISIBLE':'Check all visible rows; preserve hidden checks',
                'CLEAR':'Clear all checks, including hidden rows',
                'SAME':'Check materials with a matching simple shader'}.get(properties.action,'Check Materials')

    def execute(self, context):
        s = state(context)
        if self.action == 'SAME':
            m = current(s)
            sig = core.signature(m) if m else None
            if sig is None:
                self.report({'WARNING'}, 'Only simple Principled materials can be matched automatically.')
                return {'CANCELLED'}
            for r in s.rows:
                r.checked = bool(r.material and r.material != m and r.category == core.category(m) and core.signature(r.material) == sig)
        else:
            for r in s.rows:
                if self.action == 'CLEAR':
                    r.checked = False
                elif visible(s,r):
                    r.checked = True
        return {'FINISHED'}


def frame_in_view(context):
    window=context.window
    screen=window.screen if window else None
    area=context.area
    if not screen:
        return
    if not area or area.type!='VIEW_3D' or not any(a==area for a in screen.areas):
        area=next((a for a in screen.areas if a.type=='VIEW_3D'),None)
    region=next((r for r in area.regions if r.type=='WINDOW'),None) if area else None
    if not region:
        return
    try:
        with context.temp_override(area=area,region=region):
            if bpy.ops.view3d.view_selected.poll():
                bpy.ops.view3d.view_selected(use_all_regions=False)
    except (RuntimeError,TypeError,AttributeError):
        pass


class CMF_OT_pick_users(bpy.types.Operator):
    bl_idname='swbaek_cmf.pick_users'
    bl_label='Select & Frame Here'
    bl_description='Select visible objects using the material in this view layer and frame them'
    bl_options={'UNDO'}
    material_key: StringProperty(options={'HIDDEN','SKIP_SAVE'})

    @classmethod
    def poll(cls,context):
        return context.mode=='OBJECT' and context.window is not None

    def execute(self,context):
        m=lookup(self.material_key) if self.material_key else current(state(context))
        if not m:
            return {'CANCELLED'}
        layer=context.view_layer
        matches=core.find_locations(m).scenes.get(context.scene,set())
        result=[ob for ob in core.sorted_ids(matches) if layer.objects.get(ob.name)==ob
                and ob.visible_get(view_layer=layer) and not ob.hide_select]
        if not result:
            self.report({'INFO'},'No visible matches in this view layer. Try Find in Scenes.')
            return {'CANCELLED'}
        for ob in list(context.selected_objects):
            ob.select_set(False,view_layer=layer)
        for ob in result:
            ob.select_set(True,view_layer=layer)
        layer.objects.active=result[0]
        frame_in_view(context)
        self.report({'INFO'},f'Selected {len(result)} objects')
        return {'FINISHED'}


def refresh_after_edit(context):
    try:
        refresh(context)
    except (AttributeError,RuntimeError,TypeError,ReferenceError):
        state(context).ready=False


class CMF_OT_jump_use(bpy.types.Operator):
    bl_idname = 'swbaek_cmf.jump_use'
    bl_label = 'Go to Material Usage'
    bl_description = 'Switch scene and select visible matching objects in the best view layer'
    bl_options = {'INTERNAL'}

    material_key: StringProperty(options={'SKIP_SAVE'})
    scene_key: StringProperty(options={'SKIP_SAVE'})
    object_key: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        mat = lookup(self.material_key)
        scene = next((s for s in bpy.data.scenes if key(s)==self.scene_key),None)
        if not mat or not scene:
            self.report({'WARNING'}, 'Material or scene changed. Run Find Uses again.')
            return {'CANCELLED'}
        try:
            matches = core.find_locations(mat).scenes.get(scene,set())
            if self.object_key:
                matches = {ob for ob in matches if key(ob)==self.object_key}
            if not matches:
                self.report({'WARNING'}, 'No matching objects remain in that scene.')
                return {'CANCELLED'}
            selected, layer_name = core.jump_to_usage(context,scene,matches)
        except (AttributeError,RuntimeError,TypeError,ReferenceError) as err:
            self.report({'WARNING'},str(err))
            return {'CANCELLED'}
        if selected:
            frame_in_view(context)
        skipped = len(matches)-len(selected)
        note=f'{scene.name}: selected {len(selected)}'
        if skipped:
            note+=f' | {skipped} hidden or not selectable'
        if state(context).finder_key==self.material_key:
            state(context).finder_status=note
        self.report({'INFO'},note)
        return {'FINISHED'}


def tag_finder_redraw(context):
    window=context.window
    if window and window.screen:
        for area in window.screen.areas:
            if area.type=='VIEW_3D':
                area.tag_redraw()


class CMF_OT_find_uses(bpy.types.Operator):
    bl_idname='swbaek_cmf.find_uses'
    bl_label='Find in Scenes'
    bl_description='Show the scene and object results in the CMF sidebar'
    material_key: StringProperty(options={'HIDDEN','SKIP_SAVE'})
    close: BoolProperty(options={'HIDDEN','SKIP_SAVE'})

    @classmethod
    def poll(cls,context):
        return context.window is not None and state(context).ready

    def execute(self,context):
        s=state(context)
        if self.close:
            FIND_RESULTS.pop(key(context.window_manager),None)
            s.finder_key=''
            s.finder_status=''
            tag_finder_redraw(context)
            return {'FINISHED'}
        m=lookup(self.material_key) if self.material_key else current(s)
        if not m:
            self.report({'INFO'},'Click a material first.')
            return {'CANCELLED'}
        if s.finder_key!=key(m):
            s.finder_query=''
            s.finder_page=1
        s.finder_key=key(m)
        s.finder_status=''
        try:
            found=core.find_locations(m)
            # Keep plain keys and names in the panel cache; undo or external
            # deletion must not leave references to freed RNA objects in draw().
            groups=tuple((key(scene),scene.name_full,
                          tuple((key(o),o.name_full,found.label(o)) for o in core.sorted_ids(items)))
                         for scene,items in found.scenes.items())
            FIND_RESULTS[key(context.window_manager)]=(len(found.applied_objects),groups,
                                                       bool(found.non_object or found.without_scene))
        except (AttributeError,RuntimeError,TypeError,ReferenceError) as err:
            FIND_RESULTS.pop(key(context.window_manager),None)
            s.finder_status=f'Search failed: {err}'
            self.report({'WARNING'},s.finder_status)
        tag_finder_redraw(context)
        return {'FINISHED'}


def draw_finder(layout,context,s):
    layout.operator_context='EXEC_DEFAULT'
    top=layout.row(align=True)
    top.operator(CMF_OT_find_uses.bl_idname,text='Back to Materials',icon='TRIA_LEFT').close=True
    top.operator(CMF_OT_find_uses.bl_idname,text='',icon='FILE_REFRESH').material_key=s.finder_key
    mat=lookup(s.finder_key)
    if mat is None:
        layout.label(text='Material no longer exists.',icon='INFO')
        return
    layout.label(text=mat.name_full,icon='MATERIAL')
    data=FIND_RESULTS.get(key(context.window_manager))
    if data is None:
        layout.label(text=s.finder_status or 'Refresh to find uses again.',icon='INFO')
        return
    count,groups,references=data
    layout.label(text=f'{count} objects / {len(groups)} scenes')
    if not groups:
        layout.label(text='No object uses found in any scene.',icon='INFO')
        if references:
            layout.label(text='Node or detached references exist.')
        return
    layout.prop(s,'finder_query',text='',icon='VIEWZOOM')
    if s.finder_status:
        layout.label(text=s.finder_status,icon='INFO')
    q=s.finder_query.strip().casefold()
    shown=[]
    active=key(context.scene) if context.scene else ''
    for scene_id,name,objects in sorted(groups,key=lambda x:(x[0]!=active,x[1].casefold())):
        visible=objects if not q or q in name.casefold() else tuple(o for o in objects if q in o[1].casefold())
        if visible:
            shown.append((scene_id,name,visible,len(objects)))
    if not shown:
        layout.label(text='No results match your filter.',icon='INFO')
        return
    page_count=max(1,(len(shown)+2)//3)
    page=min(s.finder_page,page_count)
    if page_count>1:
        row=layout.row(align=True)
        row.prop(s,'finder_page')
        row.label(text=f'{page} / {page_count}')
    for scene_id,name,objects,total in shown[(page-1)*3:page*3]:
        box=layout.box()
        row=box.row(align=True)
        row.label(text=f'{name} ({total})',icon='SCENE_DATA')
        op=row.operator(CMF_OT_jump_use.bl_idname,text='Select All')
        op.scene_key,op.material_key,op.object_key=scene_id,s.finder_key,''
        for oid,name,label in objects[:6]:
            row=box.row(align=True)
            op=row.operator(CMF_OT_jump_use.bl_idname,text=name,icon='OUTLINER_OB_EMPTY' if label=='Collection instance' else 'OBJECT_DATA')
            op.scene_key,op.material_key,op.object_key=scene_id,s.finder_key,oid
        if len(objects)>6:
            box.label(text=f'+{len(objects)-6} more; search by name')


_QUICK_ACTIONS=[
    ('RENAME','Auto Rename','Normalize names of checked materials or the active row; edit the active name field for a custom name'),
    ('MERGE','Merge Numbered','Merge copies like .001 and dash-number variants with an existing base; updates references across scenes'),
    ('UNLOCK','Unlock','Remove Asset Mark and Fake User'),
    ('DELETE','Delete','Immediately delete materials and unlink their users'),
    ('PROTECT','Protect','Keep local materials via Fake User'),
    ('REPLACE','Replace','Swap all checked materials to the highlighted row, including checks under other filters. Linked instances are not realized.'),
    ('SYNC','Sync Viewport','Update Solid display only from the material names and nodes'),
]
_QUICK_LABELS={i:label for i,label,_ in _QUICK_ACTIONS}


def checked_visible(s):
    return [r.material for r in s.rows if r.checked and visible(s,r)]


def quick_subjects(s,action):
    if action=='REPLACE':
        return [r.material for r in s.rows if r.checked and r.material]
    checked=checked_visible(s)
    if checked or any(r.checked and r.material for r in s.rows):
        return checked
    active=current(s)
    if active is None:
        return []
    if action=='MERGE' and not s.rows[s.index].numbered:
        candidates=[r.material for r in s.rows if visible(s,r)]
        variants,_=core.force_groups(candidates)
        siblings=[m for m,base in variants.items() if base==active]
        if siblings:
            return siblings
    return [active]


def quick_name(mat, names):
    old=mat.name
    suggested,reason,hint=naming.plan_name(mat,core.contextual_hint(SNAPSHOT.get(mat)))
    review=reason if not suggested and reason.startswith('Review:') else None
    if not suggested:
        suggested=naming.cleanup_label(old)
    if not suggested or suggested==old:
        return False,review
    new=naming.unique_name(suggested,old,names)
    if not new or new==old:
        return False,review
    if naming.ARCHIVE not in mat:
        mat[naming.ARCHIVE]=old
    if hint and naming.SOURCE not in mat:
        mat[naming.SOURCE]=hint
    mat.name=new
    names.discard(old)
    names.add(mat.name)
    return True,review


def quick_viewport(mat):
    changes=naming.viewport_plan(mat,mat.name)
    if not changes or not naming.display_changes(mat,changes):
        return False
    for k,v in changes.items():
        setattr(mat,k,v)
    return True


class CMF_OT_quick(bpy.types.Operator):
    bl_idname='swbaek_cmf.quick'
    bl_label='Material Action'
    bl_options={'UNDO'}
    action: EnumProperty(items=_QUICK_ACTIONS,options={'SKIP_SAVE'})

    @classmethod
    def poll(cls,context):
        return context.mode=='OBJECT' and state(context).ready

    @classmethod
    def description(cls,context,properties):
        return next((desc for key,_,desc in _QUICK_ACTIONS if key==properties.action),'Edit materials')

    def execute(self,context):
        s=state(context)
        action=self.action
        mats=quick_subjects(s,action)
        if action=='REPLACE':
            target=current(s)
            if target is None:
                self.report({'WARNING'},'Click the destination material in the list.')
                return {'CANCELLED'}
            mats=[m for m in mats if m!=target]
        else:
            target=None
        if not mats:
            self.report({'INFO'},'Check the source materials first.' if action=='REPLACE' else
                        'Show the checked materials or clear the hidden checks.' if any(r.checked and r.material for r in s.rows) else 'Check rows or click a material first.')
            return {'CANCELLED'}
        affected=deleted=synced=blocked=kept=0
        reviews=[]
        errors=[]
        try:
            if action in {'UNLOCK','DELETE','MERGE','REPLACE'}:
                p=core.force_plan(mats,action,target)
                blocked=len(p.blocked)
                affected,deleted,errors=core.force_apply(p,s.delete_merged)
                if action in {'REPLACE','MERGE','UNLOCK'} and p.linked:
                    done, removed, kept, detail = linked.apply_paths(p.linked,s.delete_merged,action)
                    affected += done
                    deleted += removed
                    errors.extend(detail)
                else:
                    kept = 0
                if p.blocked:
                    errors.extend(f'{n}: {v}' for n,v in p.blocked.items())
            else:
                names={m.name for m in bpy.data.materials} if action=='RENAME' else set()
                for m in core.sorted_ids(set(mats)):
                    if not core.edit_ok(m) or m.is_runtime_data or m.is_evaluated:
                        blocked+=1
                        errors.append(f'{m.name_full}: linked or read-only')
                        continue
                    try:
                        if action=='PROTECT':
                            if not m.use_fake_user:
                                m.use_fake_user=True
                                affected+=1
                        elif action=='RENAME':
                            did,review=quick_name(m,names)
                            if review:
                                reviews.append(f'{m.name}: {review}')
                            if did:
                                affected+=1
                                synced+=int(quick_viewport(m))
                        else:
                            synced+=int(quick_viewport(m))
                    except (RuntimeError,ReferenceError,AttributeError,TypeError,ValueError) as exc:
                        errors.append(f'{m.name_full}: {exc}')
        except (RuntimeError,ReferenceError,AttributeError,TypeError,ValueError) as exc:
            errors.append(str(exc))
        if synced and getattr(context,'area',None) and context.area.type=='VIEW_3D':
            shade=context.area.spaces.active.shading
            if shade.type=='SOLID':
                shade.color_type='MATERIAL'
            context.area.tag_redraw()
        if affected or synced:
            refresh_after_edit(context)
        result=f'{_QUICK_LABELS[action]}: {affected if action!="SYNC" else synced}'
        if action in {'MERGE','REPLACE'}:
            result+=f' | Removed: {deleted}'
        if kept:
            result+=f' | Library sources kept: {kept}'
        if blocked:
            result+=f' | Blocked: {blocked}'
        if reviews:
            result+=f' | {len(reviews)} need review'
        if not affected and not synced and not errors and not reviews:
            result+=' | No changes needed' if action in {'RENAME','SYNC','UNLOCK','PROTECT'} else ' | No numbered copies or eligible references'
        s.quick_report=result
        s.quick_detail=errors[0] if errors else (reviews[0] if reviews else '')
        self.report({'WARNING' if errors else 'INFO'},result+(' | '+errors[0] if errors else ''))
        return {'FINISHED'} if affected or synced else {'CANCELLED'}


class CMF_OT_clean_slots(bpy.types.Operator):
    bl_idname='swbaek_cmf.clean_slots'
    bl_label='Clean Unused Slots'
    bl_description='Remove unused material slots on meshes across all scenes. Keeps materials and verifies eligible Geometry Nodes output'
    bl_options={'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode=='OBJECT'

    def execute(self,context):
        s=state(context)
        try:
            slots,objects,skipped,details=core.clean_unused_mesh_slots()
        except RuntimeError as err:
            s.quick_report='Cleanup interrupted'
            s.quick_detail=str(err)
            self.report({'WARNING'},s.quick_detail)
            return {'FINISHED'} # Keep the undo step for an interrupted edit.
        if slots and s.ready:
            refresh_after_edit(context)
        s.quick_report=f'Removed {slots} slots / {objects} objects'
        if skipped:
            s.quick_report+=f' | Skipped {skipped} meshes'
        s.quick_detail=details[0] if details else ''
        self.report({'INFO'},s.quick_report)
        return {'FINISHED'} if slots else {'CANCELLED'}


class CMF_OT_manual_name(bpy.types.Operator):
    bl_idname='swbaek_cmf.manual_name'
    bl_label='Set Material Name'
    bl_options={'UNDO'}

    def execute(self,context):
        s=state(context)
        m=current(s)
        new=s.quick_name.strip()
        if (not core.edit_ok(m) or key(m)!=s.quick_name_key or m.name!=s.quick_old_name
                or not new or len(new.encode('utf8'))>63 or not new.isprintable()):
            self.report({'WARNING'},'Enter a valid name for an editable material.')
            return {'CANCELLED'}
        if new==m.name:
            return {'CANCELLED'}
        unique=naming.unique_name(new,m.name,{x.name for x in bpy.data.materials})
        if not unique:
            return {'CANCELLED'}
        if naming.ARCHIVE not in m:
            m[naming.ARCHIVE]=m.name
        m.name=unique
        refresh_after_edit(context)
        s.quick_name=''
        s.quick_show_name=False
        s.quick_report=f'Renamed to {unique}'
        s.quick_detail=''
        return {'FINISHED'}


class CMF_OT_edit_name(bpy.types.Operator):
    bl_idname='swbaek_cmf.edit_name'
    bl_label='Edit Active Name'

    @classmethod
    def poll(cls,context):
        return core.edit_ok(current(state(context)))

    def execute(self,context):
        s=state(context)
        m=current(s)
        s.quick_show_name=not s.quick_show_name or s.quick_name_key!=key(m)
        s.quick_name_key,s.quick_old_name=key(m),m.name
        s.quick_name=m.name
        return {'FINISHED'}


class CMF_OT_rename_material(bpy.types.Operator):
    bl_idname='swbaek_cmf.rename_material'
    bl_label='Rename Material'
    bl_options={'UNDO'}
    bl_property='new_name'
    material_key: StringProperty(options={'HIDDEN','SKIP_SAVE'})
    new_name: StringProperty(name='Name',options={'SKIP_SAVE'})

    def invoke(self,context,event):
        m=lookup(self.material_key) if self.material_key else current(state(context))
        if not core.edit_ok(m):
            return {'CANCELLED'}
        self.material_key=key(m)
        self.new_name=m.name
        return context.window_manager.invoke_props_dialog(self,width=330,confirm_text='Rename')

    def draw(self,context):
        row=self.layout.row()
        row.activate_init=True
        row.prop(self,'new_name',text='')

    @classmethod
    def execute_for(cls,context,m,new):
        new=new.strip()
        if not core.edit_ok(m) or not new or len(new.encode('utf8'))>63 or not new.isprintable():
            return None
        if new==m.name:
            return m.name
        unique=naming.unique_name(new,m.name,{x.name for x in bpy.data.materials})
        if not unique:
            return None
        if naming.ARCHIVE not in m:
            m[naming.ARCHIVE]=m.name
        m.name=unique
        s=state(context)
        if s.ready:
            update_material_row(s,m)
        s.quick_report=f'Renamed to {m.name}'
        s.quick_detail=''
        return m.name

    def execute(self,context):
        if self.execute_for(context,lookup(self.material_key),self.new_name) is None:
            self.report({'WARNING'},'Enter a valid name for an editable material.')
            return {'CANCELLED'}
        return {'FINISHED'}


def cmf_material_sidebar(context):
    area=getattr(context,'area',None)
    region=getattr(context,'region',None)
    if (area is None or area.type!='VIEW_3D' or region is None or region.type!='UI' or
            getattr(region,'active_panel_category',None)!='Material Cleanup' or not getattr(context,'window_manager',None)):
        return False
    s=state(context)
    return s.ready and not s.finder_key and not (s.ai_enabled and s.ai_open)


class CMF_OT_sidebar_delete(bpy.types.Operator):
    bl_idname='swbaek_cmf.sidebar_delete'
    bl_label='Delete CMF Materials'
    bl_description='X / Delete in the CMF sidebar removes the visible checked materials, or the active material'
    bl_options={'INTERNAL'}

    @classmethod
    def poll(cls,context):
        return (getattr(context,'mode',None)=='OBJECT' and cmf_material_sidebar(context) and
                bool(quick_subjects(state(context),'DELETE')))

    def execute(self,context):
        return bpy.ops.swbaek_cmf.quick('EXEC_DEFAULT',action='DELETE')


def ensure_delete_listener(context):
    win=context.window
    if bpy.app.background or not win:
        return
    uid=win.as_pointer()
    if uid in DELETE_LISTENERS or uid in DELETE_PENDING:
        return
    DELETE_PENDING.add(uid)
    generation=DELETE_LISTENER_GENERATION

    def start():
        DELETE_PENDING.discard(uid)
        if generation is not DELETE_LISTENER_GENERATION or not hasattr(bpy.types.WindowManager,'swbaek_cmf'):
            return None
        wm=bpy.context.window_manager
        window=next((w for w in wm.windows if w.as_pointer()==uid),None) if wm else None
        if not window or not window.screen:
            return None
        area=next((x for x in window.screen.areas if x.type=='VIEW_3D'),None)
        if area:
            with bpy.context.temp_override(window=window,area=area):
                bpy.ops.swbaek_cmf.delete_listener('INVOKE_DEFAULT')
        return None
    bpy.app.timers.register(start,first_interval=.03)


class CMF_OT_delete_listener(bpy.types.Operator):
    bl_idname='swbaek_cmf.delete_listener'
    bl_label='CMF Keyboard Focus'
    bl_options={'INTERNAL'}

    def invoke(self,context,event):
        if not context.window:
            return {'CANCELLED'}
        self.uid=context.window.as_pointer()
        self.generation=DELETE_LISTENER_GENERATION
        if self.uid in DELETE_LISTENERS:
            return {'CANCELLED'}
        DELETE_LISTENERS.add(self.uid)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self,context,event):
        if self.generation is not DELETE_LISTENER_GENERATION or not context.window:
            DELETE_LISTENERS.discard(self.uid)
            return {'CANCELLED'}
        if event.value!='PRESS':
            return {'PASS_THROUGH'}
        if event.type in {'LEFTMOUSE','RIGHTMOUSE','MIDDLEMOUSE','TAB','ESC'}:
            # Native text inputs and other UI take focus. A row click/check
            # re-arms through that property's update after the UI handles it.
            DELETE_FOCUS.pop(self.uid,None)
            return {'PASS_THROUGH'}
        if event.type not in {'X','DEL'} or any((event.ctrl,event.alt,event.shift,event.oskey)) or getattr(event,'is_repeat',False):
            return {'PASS_THROUGH'}
        focus=DELETE_FOCUS.get(self.uid)
        win=context.window
        if not focus or not win.screen:
            return {'PASS_THROUGH'}
        area=next((a for a in win.screen.areas if a.as_pointer()==focus[0] and a.type=='VIEW_3D'),None)
        ui=next((r for r in area.regions if r.type=='UI' and r.as_pointer()==focus[1]),None) if area else None
        if (not ui or not area.spaces.active.show_region_ui or
                not (ui.x<=event.mouse_x<ui.x+ui.width and ui.y<=event.mouse_y<ui.y+ui.height)):
            return {'PASS_THROUGH'}
        with context.temp_override(window=win,area=area,region=ui):
            if bpy.ops.swbaek_cmf.sidebar_delete.poll():
                bpy.ops.swbaek_cmf.sidebar_delete('EXEC_DEFAULT')
                return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}

    def cancel(self,context):
        DELETE_LISTENERS.discard(self.uid)
        DELETE_FOCUS.pop(self.uid,None)


class CMF_OT_sidebar_rename(bpy.types.Operator):
    bl_idname='swbaek_cmf.sidebar_rename'
    bl_label='Rename Selected CMF Material'

    @classmethod
    def poll(cls,context):
        region=context.region
        return (context.area is not None and context.area.type=='VIEW_3D' and
                region is not None and region.type=='UI' and
                getattr(region,'active_panel_category',None)=='Material Cleanup' and
                context.window_manager is not None and core.edit_ok(current(state(context))))

    def invoke(self,context,event):
        m=current(state(context))
        return bpy.ops.swbaek_cmf.rename_material('INVOKE_DEFAULT',material_key=key(m))


def row_from_menu(context):
    item=getattr(context,'swbaek_cmf_row',None)
    return item.material if item else None


class CMF_MT_row_categories(bpy.types.Menu):
    bl_idname='CMF_MT_row_categories'
    bl_label='Move to Category'

    def draw(self,context):
        s=state(context)
        seed=row_from_menu(context) or current(s)
        targets=category_subjects(s,seed)
        l=self.layout
        l.operator_context='EXEC_DEFAULT'
        if not targets:
            l.label(text='Check or click a material',icon='INFO')
            return
        target_ids={key(m) for m in targets}
        hidden=sum(1 for r in s.rows if r.material_key in target_ids and not visible(s,r))
        l.label(text=(f'{len(targets)} checked' + (f' ({hidden} hidden)' if hidden else '')) if
                any(r.checked and r.material for r in s.rows) else targets[0].name)
        l.separator()
        allowed=l.column()
        allowed.enabled=any(core.edit_ok(m) for m in targets)
        ids=','.join(key(m) for m in targets)
        actual={material_group(m,core.category(m)) for m in targets}
        for value,label,_ in GROUPS:
            op=allowed.operator(CMF_OT_category.bl_idname,text=label,
                                icon='CHECKMARK' if actual=={value} else ICON.get(value,'BLANK1'))
            op.material_keys,op.value=ids,value
        allowed.separator()
        op=allowed.operator(CMF_OT_category.bl_idname,text='Reset to Auto',icon='FILE_REFRESH')
        op.material_keys,op.value=ids,'AUTO'


def draw_row_context(self,context):
    m=row_from_menu(context)
    if not m:
        return
    lst=getattr(context,'ui_list',None)
    if lst is not None and lst.bl_idname != CMF_UL_materials.__name__:
        return
    l=self.layout
    l.separator()
    nav=l.column()
    nav.operator_context='EXEC_DEFAULT'
    nav.operator(CMF_OT_pick_users.bl_idname,icon='RESTRICT_SELECT_OFF').material_key=key(m)
    nav.operator(CMF_OT_find_uses.bl_idname,text='Find in Scenes',icon='VIEWZOOM').material_key=key(m)
    row=l.column()
    row.enabled=core.edit_ok(m)
    row.operator_context='INVOKE_DEFAULT'
    row.operator(CMF_OT_rename_material.bl_idname,text='Rename Material',icon='GREASEPENCIL').material_key=key(m)
    l.menu(CMF_MT_row_categories.bl_idname,text='Move to Category',icon='FILE_FOLDER')


class CMF_MT_more(bpy.types.Menu):
    bl_idname='CMF_MT_more'
    bl_label='More'

    def draw(self,context):
        s=state(context)
        l=self.layout
        l.operator_context='EXEC_DEFAULT'
        l.operator(CMF_OT_find_uses.bl_idname,text='Find in Scenes',icon='VIEWZOOM')
        l.operator_context='EXEC_DEFAULT'
        l.operator(CMF_OT_pick_users.bl_idname,text='Select Objects Here')
        l.operator(CMF_OT_quick.bl_idname,text='Sync Viewport').action='SYNC'
        l.operator(CMF_OT_quick.bl_idname,text='Protect').action='PROTECT'
        l.operator_context='INVOKE_DEFAULT'
        l.operator(CMF_OT_rename_material.bl_idname)
        l.operator_context='EXEC_DEFAULT'
        l.operator(CMF_OT_batch.bl_idname,text='Check Identical').action='SAME'
        l.separator()
        l.prop(s,'delete_merged')



AI_SESSIONS={}
AI_KEY=''
AI_THREAD=None
AI_QUEUE=Queue()

def ai_key():
    return AI_KEY or os.getenv('OPENAI_API_KEY','').strip()

def ai_online_allowed():
    return bool(getattr(bpy.app,'online_access',False))

def ai_targets(s):
    picked=[r for r in s.rows if r.checked and r.material]
    if not picked:
        picked=[r for r in s.rows if visible(s,r) and r.category=='UNKNOWN' and not r.material.get(GROUP_KEY)]
    if not picked and current(s):
        picked=[s.rows[s.index]]
    return [r.material for r in picked if core.edit_ok(r.material)]

def ai_evidence(m):
    u=SNAPSHOT.get(m)
    obs=(u.applied|u.unknown) if u else set()
    roles=set(classify.normalize(m.name).split()) & ai.ROLES
    for o in list(obs)[:24]:
        roles.update(set(classify.normalize(o.name).split())&ai.ROLES)
    if u:
        for group in sorted(u.groups)[:12]:
            roles.update(set(classify.normalize(group).split())&ai.ROLES)
    detail,_=core.classification(m,manual=False,usage=u)
    named,_=classify.match_name(m.name)
    kind,feature=naming.shader_profile(m)
    a,_=naming._appearance(m)
    traits=naming.surface_traits(m)+(list(a[1::2]) if a else [])+[feature]
    values={}
    tree=m.node_tree
    if tree and len(tree.nodes)<=256:
        out=[x for x in tree.nodes if x.type=='OUTPUT_MATERIAL' and x.is_active_output]
        if len(out)==1:
            graph=naming._Graph(tree)
            node,stack=graph.shader(out[0].inputs.get('Surface'))
            if node and node.type=='BSDF_PRINCIPLED':
                for dst,src in zip(ai.FEATURE_KEYS,('Roughness','Metallic','Transmission Weight','Coat Weight','Sheen Weight','Alpha')):
                    if node.inputs.get(src):
                        values[dst]=graph.value(node,src,stack)
    return dict(group=DETAIL_GROUP.get(detail,'OTHER' if detail!='UNKNOWN' else 'KEEP'),
                named_family=DETAIL_GROUP.get(named,'KEEP'),traits=traits,roles=roles,objects=len(obs),**values)

def ai_status_redraw():
    for wm in bpy.data.window_managers:
        for window in wm.windows:
            if window.screen:
                for area in window.screen.areas:
                    if area.type=='VIEW_3D':
                        area.tag_redraw()

def ai_poll_response():
    try:
        uid,batch,result,error=AI_QUEUE.get_nowait()
    except Empty:
        if AI_THREAD and AI_THREAD.is_alive():
            return .2
        return None
    st=AI_SESSIONS.get(uid)
    if st and st['batch']==batch:
        st['busy']=False
        st['result']=result
        st['status']=error or f'{len(result)} suggestions. Nothing applied.'
    ai_status_redraw()
    return None

def ai_worker(uid,batch,records,secret):
    # No bpy or live scene objects in the worker.
    try:
        AI_QUEUE.put((uid,batch,ai.review_online(records,secret),''))
    except ai.ReviewError as error:
        AI_QUEUE.put((uid,batch,{},str(error)))
    except Exception:
        AI_QUEUE.put((uid,batch,{},'Unexpected response. No automatic retry.'))

class CMF_OT_ai_key(bpy.types.Operator):
    bl_idname='swbaek_cmf.ai_key'
    bl_label='OpenAI API Key (This Session)'
    bl_options={'INTERNAL'}
    secret: StringProperty(name='API Key',subtype='PASSWORD',options={'SKIP_SAVE'})
    def invoke(self,context,event):
        self.secret=''
        return context.window_manager.invoke_props_dialog(self,width=370)
    def draw(self,context):
        self.layout.label(text='Stored in memory until Blender closes.')
        self.layout.label(text='Leave blank to clear the session key.')
        self.layout.prop(self,'secret')
    def execute(self,context):
        global AI_KEY
        value=self.secret.strip()
        self.secret=''
        if value and not re.fullmatch(r'[A-Za-z0-9_.-]{12,512}',value):
            self.report({'WARNING'},'Invalid API key format.')
            return {'CANCELLED'}
        AI_KEY=value
        return {'FINISHED'}

class CMF_OT_ai_review(bpy.types.Operator):
    bl_idname='swbaek_cmf.ai_review'
    bl_label='AI Review'
    bl_options={'INTERNAL'}
    action: EnumProperty(items=[
        ('OPEN','Prepare Review','Prepare an anonymized preview; no connection'),
        ('CLOSE','Back to Materials','Return to material list'),
        ('COPY','Copy ChatGPT Prompt','Review using your existing ChatGPT session'),
        ('PASTE','Import ChatGPT JSON','Paste suggestions from ChatGPT'),
        ('SEND','Send to OpenAI','Send only the displayed types of evidence to the OpenAI API')],options={'SKIP_SAVE'})
    @classmethod
    def poll(cls,context):
        return context.window_manager is not None and state(context).ready
    def execute(self,context):
        global AI_THREAD
        s=state(context)
        wm=context.window_manager
        uid=key(wm)
        st=AI_SESSIONS.get(uid)
        if self.action=='CLOSE':
            s.ai_open=False
            return {'FINISHED'}
        if not s.ai_enabled:
            return {'CANCELLED'}
        if self.action=='OPEN':
            if st and st['busy']:
                s.ai_open=True
                return {'FINISHED'}
            mats=ai_targets(s)
            if not mats:
                self.report({'INFO'},'Check or click an editable material.')
                return {'CANCELLED'}
            batch=secrets.token_hex(4)
            chosen=mats[:ai.LIMIT]
            entries=ai.sanitize([ai_evidence(m) for m in chosen])
            for row in entries:
                row['id']=batch+'-'+row['id']
            AI_SESSIONS[uid]=dict(batch=batch,entries=entries,
                materials={r['id']:(key(m),m.name) for r,m in zip(entries,chosen)},
                result={},busy=False,status=(f'{len(chosen)} of {len(mats)} ready' if len(chosen)<len(mats) else f'{len(chosen)} ready'))
            s.ai_open=True
            return {'FINISHED'}
        if not st or not s.ai_open or st['busy']:
            return {'CANCELLED'}
        try:
            if self.action=='COPY':
                wm.clipboard=ai.export_prompt(st['entries'])
                st['status']='Prompt copied. Paste it in ChatGPT.'
            elif self.action=='PASTE':
                st['result']=ai.validate(wm.clipboard,set(st['materials']))
                st['status']=f'{len(st["result"])} results. Nothing applied.'
            elif self.action=='SEND':
                if not ai_online_allowed():
                    raise ai.ReviewError('Allow Online Access in Blender Preferences first.')
                if not ai_key():
                    raise ai.ReviewError('Set an OpenAI API key first.')
                if AI_THREAD and AI_THREAD.is_alive():
                    raise ai.ReviewError('An AI review is already running.')
                st['busy']=True
                st['status']='Waiting for OpenAI...'
                st['result']={}
                AI_THREAD=Thread(target=ai_worker,args=(uid,st['batch'],st['entries'],ai_key()),daemon=True)
                AI_THREAD.start()
                if not bpy.app.timers.is_registered(ai_poll_response):
                    bpy.app.timers.register(ai_poll_response,first_interval=.2)
        except ai.ReviewError as error:
            st['status']=str(error)
            self.report({'WARNING'},st['status'])
            return {'CANCELLED'}
        return {'FINISHED'}

class CMF_OT_ai_apply(bpy.types.Operator):
    bl_idname='swbaek_cmf.ai_apply'
    bl_label='Apply AI Suggestion'
    bl_description='Apply selected AI suggestions without changing shaders or manually pinned categories'
    bl_options={'INTERNAL','UNDO'}
    item_id: StringProperty(options={'HIDDEN','SKIP_SAVE'})
    apply_all: BoolProperty(name='Apply All',options={'HIDDEN','SKIP_SAVE'})

    @classmethod
    def poll(cls,context):
        return context.mode=='OBJECT' and context.window_manager is not None

    def execute(self,context):
        s=state(context)
        st=AI_SESSIONS.get(key(context.window_manager))
        if not st or not s.ai_open or not s.ai_enabled or st['busy']:
            return {'CANCELLED'}
        ids=list(st['result']) if self.apply_all else [self.item_id]
        done=skipped=kept=pinned=0
        for uid in ids:
            base=st['materials'].get(uid)
            result=st['result'].get(uid)
            if result and result['group']=='KEEP':
                kept+=1
                continue
            m=lookup(base[0]) if base else None
            if not result or not core.edit_ok(m) or m.name!=base[1]:
                skipped+=1
                continue
            n=result['name']
            if n and CMF_OT_rename_material.execute_for(context,m,n) is None:
                skipped+=1
                continue
            if m.get(GROUP_KEY) or m.get(core.CAT_KEY):
                pinned+=1
            else:
                m[GROUP_KEY]=result['group']
                update_material_rows(s,[m])
            del st['result'][uid]
            done+=1
        st['status']=f'Applied {done}'
        if kept:
            st['status']+=f' | Kept {kept}'
        if pinned:
            st['status']+=f' | Pinned {pinned}'
        if skipped:
            st['status']+=f' | Skipped {skipped}: prepare a new review'
        self.report({'INFO'},st['status'])
        return {'FINISHED'} if done else {'CANCELLED'}


def draw_ai(layout,context,s):
    layout.operator_context='EXEC_DEFAULT'
    row=layout.row(align=True)
    row.operator(CMF_OT_ai_review.bl_idname,text='Back to Materials',icon='TRIA_LEFT').action='CLOSE'
    layout.label(text='AI Review | suggestions only')
    st=AI_SESSIONS.get(key(context.window_manager))
    if not st:
        layout.label(text='Prepare another batch.')
        return
    layout.label(text=st['status'],icon='INFO')
    layout.label(text='Names, file paths and images are not sent.')
    layout.label(text='Shared: shader values, role tags and counts.')
    actions=layout.column(align=True)
    actions.enabled=not st['busy']
    row=actions.row(align=True)
    row.operator(CMF_OT_ai_review.bl_idname,text='Copy ChatGPT Prompt',icon='COPYDOWN').action='COPY'
    actions.operator(CMF_OT_ai_review.bl_idname,text='Paste ChatGPT JSON',icon='PASTEDOWN').action='PASTE'
    row=actions.row(align=True)
    row.operator(CMF_OT_ai_review.bl_idname,text='Send to OpenAI',icon='URL').action='SEND'
    row.operator_context='INVOKE_DEFAULT'
    row.operator(CMF_OT_ai_key.bl_idname,text='',icon='KEYINGSET')
    actions.label(text=('API key ready' if ai_key() else 'No API key set')+
                       (' | Online disabled' if not ai_online_allowed() else ''))
    count=sum(r['group']!='KEEP' for r in st['result'].values())
    if count:
        layout.operator(CMF_OT_ai_apply.bl_idname,text=f'Apply All ({count})',icon='CHECKMARK').apply_all=True
    for item_id,(_,original) in st['materials'].items():
        result=st['result'].get(item_id)
        if not result:
            continue
        box=layout.box()
        box.label(text=original,icon='MATERIAL')
        box.label(text=result['name'] or 'Keep / no reliable new name')
        box.label(text=GROUP_LABEL.get(result['group'],'Keep'),icon='INFO')
        box.label(text=result['reason'])
        if result['group']!='KEEP':
            box.operator(CMF_OT_ai_apply.bl_idname,text='Apply Suggestion').item_id=item_id



class CMF_PT_main(bpy.types.Panel):
    bl_space_type='VIEW_3D'
    bl_region_type='UI'
    bl_category='Material Cleanup'
    bl_label='Material Cleanup & Merge'

    def draw(self,context):
        s=state(context)
        l=self.layout
        l.operator_context='EXEC_DEFAULT'
        if s.finder_key:
            draw_finder(l,context,s)
            return
        if s.ai_open and s.ai_enabled and s.ready:
            draw_ai(l,context,s)
            return
        top=l.row(align=True)
        top.operator(CMF_OT_scan.bl_idname,text='Scan Materials',icon='FILE_REFRESH')
        if s.ready:
            top.menu(CMF_MT_more.bl_idname,text='More')
        else:
            l.operator(CMF_OT_clean_slots.bl_idname,icon='BRUSH_DATA')
            if s.quick_report:
                l.label(text=s.quick_report,icon='INFO')
            if s.quick_detail:
                l.label(text=s.quick_detail,icon='ERROR')
            return
        row=l.row(align=True)
        row.prop(s,'search',text='',icon='VIEWZOOM')
        row.prop(s,'category_filter',text='')
        l.prop(s,'usage',text='')
        ensure_delete_listener(context)
        l.template_list('CMF_UL_materials','material_inventory',s,'rows',s,'index',rows=8)
        checks=l.row(align=True)
        m=current(s)
        all_sources=quick_subjects(s,'REPLACE')
        n=len(checked_visible(s))
        total=len(all_sources)
        hidden=total-n
        checks.label(text=f'{total} checked' + (f' ({hidden} hidden)' if hidden else '') if total else 'Click or check')
        checks.operator(CMF_OT_batch.bl_idname,text='',icon='CHECKMARK').action='VISIBLE'
        clear=checks.row(align=True)
        clear.enabled=bool(total)
        clear.operator(CMF_OT_batch.bl_idname,text='',icon='X').action='CLEAR'
        category=checks.row(align=True)
        category.enabled=bool(total or m)
        category.menu(CMF_MT_row_categories.bl_idname,text='',icon='FILE_FOLDER')
        if m:
            info=l.row(align=True)
            r=s.rows[s.index]
            info.label(text=m.name_full,icon=ICON.get(r.group,'MATERIAL'))
            info.label(text=f'{r.applied}' + ('+' if r.references or r.uncertain else ''),icon='OBJECT_DATA')
            info.operator(CMF_OT_find_uses.bl_idname,text='',icon='VIEWZOOM').material_key=key(m)
        replace=l.row(align=True)
        count=sum(mat!=m for mat in all_sources)
        replace.enabled=bool(count and m and context.mode=='OBJECT')
        replace.operator(CMF_OT_quick.bl_idname,text=f'Replace {count} with Active' if count else 'Replace with Active',icon='FILE_REFRESH').action='REPLACE'
        area=l.column(align=True)
        area.enabled=bool((n if total else m) and context.mode=='OBJECT')
        row=area.row(align=True)
        row.operator(CMF_OT_quick.bl_idname,text='Auto Rename',icon='GREASEPENCIL').action='RENAME'
        row.operator(CMF_OT_quick.bl_idname,text='Merge Numbered',icon='AUTOMERGE_ON').action='MERGE'
        row=area.row(align=True)
        row.operator(CMF_OT_quick.bl_idname,text='Unlock',icon='UNLOCKED').action='UNLOCK'
        delrow=row.row(align=True)
        delrow.alert=True
        delrow.operator(CMF_OT_quick.bl_idname,text='Delete',icon='TRASH').action='DELETE'
        l.operator(CMF_OT_clean_slots.bl_idname,icon='BRUSH_DATA')
        ai_row=l.row(align=True)
        ai_row.prop(s,'ai_enabled')
        if s.ai_enabled:
            ai_row.operator(CMF_OT_ai_review.bl_idname,text='Prepare Review',icon='VIEWZOOM').action='OPEN'
        if s.quick_show_name and core.edit_ok(m) and key(m)==s.quick_name_key:
            row=l.row(align=True)
            row.prop(s,'quick_name',text='')
            row.operator(CMF_OT_manual_name.bl_idname,text='Set Name')
        if s.quick_report:
            l.label(text=s.quick_report,icon='INFO')
        if s.quick_detail:
            l.label(text=s.quick_detail,icon='ERROR')

CLASSES=(CMF_Row,CMF_State,CMF_UL_materials,CMF_OT_scan,CMF_OT_category,
         CMF_OT_batch,CMF_OT_pick_users,CMF_OT_jump_use,CMF_OT_find_uses,CMF_OT_quick,
         CMF_OT_clean_slots,CMF_OT_manual_name,CMF_OT_edit_name,CMF_OT_rename_material,
         CMF_OT_sidebar_rename,CMF_OT_sidebar_delete,CMF_OT_delete_listener,CMF_MT_row_categories,CMF_MT_more,CMF_OT_ai_key,CMF_OT_ai_review,CMF_OT_ai_apply,CMF_PT_main)


@bpy.app.handlers.persistent
def clear_cache(*_args):
    DELETE_FOCUS.clear()
    SNAPSHOT.clear()
    MATERIALS.clear()
    SIGNATURES.clear()
    FIND_RESULTS.clear()
    AI_SESSIONS.clear()
    for wm in bpy.data.window_managers:
        if hasattr(wm,"swbaek_cmf"):
            s=wm.swbaek_cmf
            s.rows.clear()
            s.quick_name=""
            s.quick_show_name=False
            s.quick_report=""
            s.quick_detail=""
            s.finder_key=''
            s.finder_status=''
            s.ai_open=False
            s.ready=False


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.swbaek_cmf = PointerProperty(type=CMF_State, options={'SKIP_SAVE'})
    bpy.app.handlers.load_post.append(clear_cache)
    bpy.app.handlers.load_post.append(restore_name_watch)
    watch_material_names()
    bpy.app.handlers.undo_post.append(clear_cache)
    bpy.app.handlers.redo_post.append(clear_cache)
    bpy.types.UI_MT_list_item_context_menu.append(draw_row_context)
    wm=bpy.context.window_manager
    kc=wm.keyconfigs.addon if wm else None
    if kc:
        km=kc.keymaps.new(name='User Interface',space_type='EMPTY',region_type='WINDOW')
        kmi=km.keymap_items.new(CMF_OT_sidebar_rename.bl_idname,'F2','PRESS',head=True)
        CMF_KEYMAP_ITEMS.append((km,kmi))



def unregister():
    global AI_KEY, DELETE_LISTENER_GENERATION
    AI_KEY=''
    DELETE_FOCUS.clear()
    DELETE_LISTENERS.clear()
    DELETE_PENDING.clear()
    DELETE_LISTENER_GENERATION=object()
    AI_SESSIONS.clear()
    if bpy.app.timers.is_registered(ai_poll_response):
        bpy.app.timers.unregister(ai_poll_response)
    for km,kmi in CMF_KEYMAP_ITEMS:
        km.keymap_items.remove(kmi)
    CMF_KEYMAP_ITEMS.clear()
    bpy.types.UI_MT_list_item_context_menu.remove(draw_row_context)
    bpy.msgbus.clear_by_owner(RENAME_MSG_OWNER)
    if restore_name_watch in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(restore_name_watch)
    for callbacks in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if clear_cache in callbacks:
            callbacks.remove(clear_cache)
    SNAPSHOT.clear()
    MATERIALS.clear()
    SIGNATURES.clear()
    FIND_RESULTS.clear()
    del bpy.types.WindowManager.swbaek_cmf
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
