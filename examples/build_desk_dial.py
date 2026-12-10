# Original demo for Material Cleanup & Merge. No linked assets.
import bpy, math, sys
from pathlib import Path
from mathutils import Vector, Quaternion
P=Path(sys.argv[-1]).resolve()
bpy.ops.wm.read_factory_settings(use_empty=True)
s=bpy.context.scene; s.name='01  /  Desk Dial · Product'
def mat(name,c,r=.4,m=0,t=0):
    b=bpy.data.materials.new(name);b.diffuse_color=(*c,1);b.use_nodes=True
    n=b.node_tree.nodes.get('Principled BSDF')
    for k,v in [('Base Color',(*c,1)),('Roughness',r),('Metallic',m),('Transmission Weight',t)]:n.inputs[k].default_value=v
    return b
plastic=mat('Plastic - Satin',(.73,.22,.075),.32)
metal=mat('Metal - Satin',(.5,.53,.57),.27,.88)
rubber=mat('Rubber - Matte',(.045,.052,.062),.61)
ink=mat('Graphics - Marking',(.83,.84,.76),.6)
screen=mat('Glass - Smoked',(.041,.065,.074),.15,.15,.23)
backdrop=mat('Studio - Background',(.10,.13,.16),.68)
unused=mat('Plastic - Test Finish',(.35,.14,.48),.39)
pl2=plastic.copy();pl3=plastic.copy();me2=metal.copy()
def bevel(o,w):
    b=o.modifiers.new('Soft machined edges','BEVEL');b.width=w;b.segments=12;b.harden_normals=True
    n=o.modifiers.new('Weighted normals','WEIGHTED_NORMAL');n.keep_sharp=True
def cube(n,loc,dim,m,b=.05):
    bpy.ops.mesh.primitive_cube_add(size=1,location=loc);o=bpy.context.object;o.name=n;o.dimensions=dim
    bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    if b:
        for f in o.data.polygons: f.use_smooth=True
        bevel(o,b)
    o.data.materials.append(m);return o
def cyl(n,loc,r,depth,m,b=.035):
    bpy.ops.mesh.primitive_cylinder_add(vertices=96,radius=r,depth=depth,location=loc)
    o=bpy.context.object;o.name=n;o.data.materials.append(m)
    for f in o.data.polygons:f.use_smooth=len(f.vertices)==4
    if b:bevel(o,b)
    return o
def point(o,target):o.rotation_euler=(Vector(target)-o.location).to_track_quat('-Z','Y').to_euler()
def text(n,body,loc,size,m):
    data=bpy.data.curves.new(n,'FONT');data.body=body;data.size=size;data.align_x='CENTER';data.materials.append(m)
    o=bpy.data.objects.new(n,data);bpy.context.scene.collection.objects.link(o);o.location=loc;return o
def device(prefix, x, y, shell, rim, full=True):
    stem=cube(prefix+' · Housing',(x,y,.22),(2.7,1.98,.42),shell,.14);stem.data.materials.append(unused)
    cube(prefix+' · Base',(x,y,.065),(2.64,1.92,.13),rubber,.065)
    cyl(prefix+' · Outer ring',(x+.42,y,.49),.67,.18,rim)
    cyl(prefix+' · Knob',(x+.42,y,.65),.53,.27,rubber,.046)
    cyl(prefix+' · Center cap',(x+.42,y,.792),.444,.032,rim,.013)
    for i in range(34):
        a=math.tau*i/34
        cyl(prefix+' · Knurl %02d'%i,(x+.42+.528*math.cos(a),y+.528*math.sin(a),.646),.031,.17,rubber,.008)
    tip=cube(prefix+' · Index',(x+.42,y+.25,.813),(.035,.126,.009),ink,.005)
    cube(prefix+' · Display',(x-.67,y,.441),(.81,1.02,.036),screen,.12)
    text(prefix+' · Digits','25:00',(x-.67,y-.046,.465),.194,ink)
    text(prefix+' · Legend','F O C U S',(x-.67,y-.29,.465),.071,ink)
    return stem
stem1=device('DESK DIAL / 01',-1.55,.16,plastic,metal)
stem2=device('DESK DIAL / 02',1.58,-.14,pl2,me2)
cube('Studio floor',(0,0,-.105),(200,200,.11),backdrop,0)
bpy.ops.object.camera_add(location=(4.8,-7.8,8));s.camera=bpy.context.object;point(s.camera,(0,0,.30))
s.camera.data.type='ORTHO';s.camera.data.ortho_scale=7.3
s.world=bpy.data.worlds.new('Soft studio');s.world.use_nodes=True;s.world.node_tree.nodes['Background'].inputs[0].default_value=(.53,.62,.75,1);s.world.node_tree.nodes['Background'].inputs[1].default_value=.3
for name,loc,power,size,col in [('Key',(-2,-4,6),750,5,(1,.86,.71)),('Fill',(4,-1,5),450,5,(.66,.82,1)),('Rim',(0,4,4),1100,3,(1,.94,.86))]:
    bpy.ops.object.light_add(type='AREA',location=loc);o=bpy.context.object;o.name=name;o.data.energy=power;o.data.shape='DISK';o.data.size=size;o.data.color=col;point(o,(0,0,0))
alt=bpy.data.scenes.new('02  /  Desk Dial · Detail')
alt_obj=stem1.copy();alt_obj.data=stem1.data.copy();alt_obj.name='Detail / Housing · duplicate in second scene';alt_obj.location=(0,0,.3);alt_obj.data.materials[0]=pl3;alt.collection.objects.link(alt_obj)
alt.world=s.world
alt_cam=s.camera.copy();alt_cam.data=s.camera.data.copy();alt_cam.location=(1.5,-4,4);point(alt_cam,(0,0,.3));alt_cam.data.ortho_scale=4.2;alt.collection.objects.link(alt_cam);alt.camera=alt_cam
for ob in list(s.objects):
    if ob.type=='LIGHT':alt.collection.objects.link(ob)
help=bpy.data.texts.new('START HERE · Desk Dial');help.write('MATERIAL CLEANUP & MERGE / DESK DIAL\nOriginal, unbranded demonstration.\n\n01  N sidebar > Material Cleanup > Scan Materials\n02  Find in Scenes on Plastic - Satin.002 to locate the detail scene\n03  Check Plastic - Satin.001, Plastic - Satin.002 and Metal - Satin.001\n04  Merge Numbered: the .001 and .002 rows should consolidate\n05  Clean Unused Slots: remove Plastic - Test Finish from each housing\n\nThe render should stay the same. Work on a copy of this demo.\n')
bpy.ops.object.select_all(action='DESELECT')
stem1.select_set(True);bpy.context.view_layer.objects.active=stem1
for screen_area in bpy.context.screen.areas if bpy.context.screen else ():
    if screen_area.type=='VIEW_3D':
        space=screen_area.spaces.active;space.region_3d.view_perspective='CAMERA'
        space.shading.type='SOLID';space.shading.color_type='MATERIAL'
        space.overlay.show_overlays=False
s.render.engine='CYCLES';s.cycles.samples=32;s.cycles.use_denoising=True
s.render.resolution_x=1600;s.render.resolution_y=950;s.render.resolution_percentage=100
s.render.image_settings.file_format='PNG'
s.render.filepath='//Desk_Dial_Hero.png'
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(P/'Desk_Dial_CMF_Demo.blend'),compress=True)
bpy.ops.render.render(write_still=True)
