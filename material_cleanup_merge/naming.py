# SPDX-License-Identifier: GPL-3.0-or-later
"""Cheap, conservative name suggestions; no writes, render, or texture IO."""
import colorsys
import math
import re

from . import classify

CODE_VERSION = (1, 0, 0)

_MATERIAL = {
    'abs':'ABS', 'pc':'PC', 'pc abs':'PC-ABS', 'pla':'PLA', 'pet':'PET',
    'petg':'PETG', 'pmma':'PMMA', 'pp':'PP', 'pa66':'PA66', 'pbt':'PBT',
    'tpu':'TPU', 'tpe':'TPE', 'acryl':'Acrylic', 'acryle':'Acrylic',
    'acrylic':'Acrylic', 'aluminum':'Aluminum', 'aluminium':'Aluminum',
    'steel':'Steel', 'stainless steel':'Stainless Steel', 'glass':'Glass',
    'silicone':'Silicone', 'rubber':'Rubber', 'fabric':'Fabric',
    'velvet':'Velvet', 'leather':'Leather', 'metal':'Metal', 'plastic':'Plastic',
}
_FINISH = {
    'matte':'Matte','matt':'Matte','gloss':'Gloss','glossy':'Gloss',
    'satin':'Satin','metallic':'Metallic','brushed':'Brushed',
    'polished':'Polished','anodized':'Anodized','anodised':'Anodized',
    'alu coat':'Aluminum Coat','aluminum coat':'Aluminum Coat',
    'chrome':'Chrome Look','chrome look':'Chrome Look','pattern':'Patterned',
    'patterned':'Patterned','clear':'Clear','frosted':'Frosted',
}
_COLOR = {c.lower():c for c in ('Black','White','Gray','Brown','Silver','Red',
    'Orange','Yellow','Green','Cyan','Blue','Purple','Pink','Beige','Navy')}
_COLOR['grey'] = 'Gray'
_ALIASES = {'disp glass':'Display Glass', 'display glass':'Display Glass',
    'logo':'Graphic - Logo', 'icon':'Graphic - Icon', '로고 png sl material':'Graphic - Logo',
    'rubber pattern tpu':'TPU - Patterned','disp':'Display'}
_GENERIC = re.compile(r'(?:material|mat|shader|default|untitled|new material|light|black)(?: \d+)?$')

def _norm(name):
    return re.sub(r"[\W_]+", " ", name.casefold()).strip()

def _named(s):
    if s in _ALIASES:
        return _ALIASES[s]
    for token in sorted(_MATERIAL, key=len, reverse=True):
        if s == token:
            return _MATERIAL[token]
        if not s.startswith(token + ' '):
            continue
        rest = s[len(token)+1:]
        finishes = sorted(_FINISH, key=len, reverse=True)
        if rest in _COLOR:
            return f'{_MATERIAL[token]} - {_COLOR[rest]}'
        for f in finishes:
            if rest == f:
                return f'{_MATERIAL[token]} - {_FINISH[f]}'
            a, _, b = rest.rpartition(' ')
            if a == f and b in _COLOR:
                return f'{_MATERIAL[token]} - {_FINISH[f]} - {_COLOR[b]}'
            a, _, b = rest.partition(' ')
            if b == f and a in _COLOR:
                return f'{_MATERIAL[token]} - {_FINISH[f]} - {_COLOR[a]}'
    return None

def _socket(sockets, identifier):
    return next((s for s in sockets if s.identifier == identifier), None)


class _Graph:
    """Follow only evidence on the active surface path, with bounded work."""
    def __init__(self, tree):
        self.tree = tree
        self.indexes = {}
        self.group_steps = 0

    def _link(self, socket):
        tree = socket.id_data
        token = tree.as_pointer()
        if token not in self.indexes:
            if len(self.indexes) >= 16 or len(tree.nodes) > 256 or len(tree.links) > 1024:
                return None
            index = {}
            for link in tree.links:
                dest = link.to_socket.as_pointer()
                if dest in index or not link.is_valid or link.is_muted:
                    index[dest] = None
                else:
                    index[dest] = link.from_socket
            self.indexes[token] = index
        return self.indexes[token].get(socket.as_pointer())


    def resolve(self, socket, stack=()):
        for _ in range(28):
            if socket is None:
                break
            if not socket.is_output:
                if not socket.is_linked:
                    return socket, stack
                socket = self._link(socket)
                continue
            node = socket.node
            if node.mute and node.type != 'REROUTE':
                break
            if node.type == 'REROUTE':
                socket = node.inputs[0]
            elif node.type == 'GROUP':
                nt = node.node_tree
                if nt is None or len(stack) >= 6 or len(nt.nodes) > 256:
                    break
                if any(parent.node_tree == nt for parent in stack):
                    break
                output = next((n for n in nt.nodes if n.type == 'GROUP_OUTPUT' and n.is_active_output), None)
                if output is None:
                    break
                socket = _socket(output.inputs, socket.identifier)
                stack = (*stack, node)
                self.group_steps += 1
            elif node.type == 'GROUP_INPUT':
                if not stack:
                    break
                socket = _socket(stack[-1].inputs, socket.identifier)
                stack = stack[:-1]
            else:
                return socket, stack
        return None, ()

    def value(self, n, name, stack):
        s, _ = self.resolve(n.inputs.get(name), stack)
        if s is None or not hasattr(s, 'default_value'):
            return None
        if s.is_output and s.node.type not in {'RGB', 'VALUE'}:
            return None
        v = s.default_value
        # Linked cross-type sockets may have Blender-specific conversions.
        original = n.inputs.get(name)
        if s.type != original.type and not {s.type, original.type} <= {'VALUE', 'INT', 'BOOLEAN'}:
            return None
        return v

    def shader(self, socket):
        stack = ()
        for _ in range(6):
            s, stack = self.resolve(socket, stack)
            if s is None or not s.is_output:
                return None, ()
            n = s.node
            if n.type != 'MIX_SHADER':
                return n, stack
            f = self.value(n, 'Fac', stack)
            if f is None or 0 < f < 1:
                return None, ()
            socket = n.inputs[1 if f <= 0 else 2]
        return None, ()


def _color(value):
    if value is None:
        return ''
    rgb = tuple(float(c) for c in value[:3])
    if not all(math.isfinite(c) and c >= 0 for c in rgb):
        return ''
    if max(rgb) < .025:
        return 'Black'
    h, s, v = colorsys.rgb_to_hsv(*tuple(c ** (1/2.2) for c in rgb))
    if s < .16:
        return 'White' if v > .87 else 'Gray'
    return ('Red' if h < .045 or h >= .96 else 'Orange' if h < .10 else
            'Yellow' if h < .18 else 'Green' if h < .44 else 'Cyan' if h < .55 else
            'Blue' if h < .72 else 'Purple' if h < .88 else 'Pink')

def _appearance(mat):
    tree = mat.node_tree
    if tree is None or len(tree.nodes) > 256:
        return None, ''
    outputs = [n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL' and n.is_active_output]
    if len(outputs) != 1:
        return None, ''
    out = outputs[0]
    if any(out.inputs.get(k) is not None and out.inputs[k].is_linked
           for k in ('Volume', 'Displacement')):
        return None, ''
    g = _Graph(tree)
    n, stack = g.shader(out.inputs.get('Surface'))
    if n is None:
        return None, ''
    def value(name):
        return g.value(n, name, stack)
    if n.type == 'EMISSION':
        strength, color = value('Strength'), _color(value('Color'))
        if strength is not None and strength > 0 and color and color != 'Black':
            return ('Emissive', '', color, ''), 'Emission' + (' inside node group' if g.group_steps else '')
        return None, ''
    if n.type != 'BSDF_PRINCIPLED':
        return None, ''
    raw = value('Base Color')
    color = _color(raw)
    r, m, t, a = (value(k) for k in ('Roughness', 'Metallic', 'Transmission Weight', 'Alpha'))
    e, ec = value('Emission Strength'), _color(value('Emission Color'))
    if a is None or a < .99 or e is None:
        return None, ''
    if e > 0 and ec and ec != 'Black':
        # Don't relabel low-level emissive additions as an emitter.
        if e >= 1 and color == 'Black':
            return ('Emissive', '', ec, ''), 'Principled emission' + (' inside node group' if g.group_steps else '')
        return None, ''
    if e > 0 and not ec:
        return None, ''
    coat, sheen = value('Coat Weight'), value('Sheen Weight')
    finish = ''
    normal, normal_stack = g.resolve(n.inputs.get('Normal'), stack)
    texture = ''
    if normal is not None and normal.is_output and normal.node.type in {'BUMP', 'NORMAL_MAP'}:
        nn = normal.node
        st = g.value(nn, 'Strength', normal_stack)
        height = nn.inputs.get('Height' if nn.type == 'BUMP' else 'Color')
        if st is not None and st > 0 and height is not None and height.is_linked:
            texture = 'Bump' if nn.type == 'BUMP' else 'Normal Map'
    if not color:
        base, _ = g.resolve(n.inputs.get('Base Color'), stack)
        if base is not None and base.is_output and base.node.type == 'TEX_IMAGE' and base.node.image:
            texture = 'Textured'
        elif not texture:
            return None, ''
    if r is not None and coat == 0 and sheen == 0 and (not normal or not normal.is_output or texture):
        finish = 'Gloss' if r <= .24 else 'Matte' if r >= .60 else 'Satin'
    family = ('Metal' if m is not None and m >= .9 and t == 0 else
              'Transmissive' if t is not None and t >= .9 and m == 0 else '')
    if raw is not None and m == 0 and t == 0 and r is not None and abs(r-.5)<.0001 and not texture:
        if all(abs(float(k)-.8)<.0001 for k in raw[:3]):
            return None, ''
    reason = 'Principled' + (' inside node group' if g.group_steps else '')
    if texture:
        reason += ' + connected ' + texture.lower()
    return (family, finish, color, texture), reason


def suggest(mat):
    old = mat.name
    stem = re.sub(r'(?:\.\d{3,})+$', '', old)
    normalized = _norm(stem)
    explicit = _named(normalized)
    if explicit:
        # Keep a confirmed finish, color or role in preference to any guess.
        if explicit in _MATERIAL.values() and explicit not in {'Plastic','Metal','Fabric'}:
            facts, reason = _appearance(mat)
            if facts and facts[0] != 'Emissive':
                family, finish, color, texture = facts
                parts = [explicit, finish, color, texture]
                candidate = ' - '.join(x for x in parts if x)
                if candidate != explicit and len(candidate.encode('utf8')) <= 63:
                    return candidate, 'Existing material name + ' + reason
        if explicit.casefold() == stem.casefold() and stem != old:
            return None
        return (explicit, 'Existing material name') if explicit != old else None
    role = {'indicator':'Indicator','status light':'Indicator'}.get(normalized)
    if role or _GENERIC.fullmatch(normalized):
        facts, reason = _appearance(mat)
        if not facts:
            return None
        family, finish, color, texture = facts
        if role:
            return (f'{role} - {color}', 'Name + ' + reason) if family == 'Emissive' else None
        if normalized == 'black' and color != 'Black':
            return None
        if normalized.startswith('light') and family != 'Emissive':
            return None
        candidate = ' - '.join(x for x in facts if x)
        if candidate and candidate != old:
            return candidate, reason
    return None


# Canonical appearance groups; specific substrates are evidence, not shader names.
_GROUPS = {
    'Plastic':'plastic plastics polymer resin abs pla pc polycarbonate pc-abs pp pe ldpe hdpe pet petg pbt pmma acrylic acryl acryle perspex nylon pa pa6 pa66 pom pvc peek asa hips',
    'Metal':'metal aluminum aluminium alu steel stainless sus sus304 sus316 ss304 ss316 al6061 al7075 titanium brass copper zinc iron chrome',
    'Rubber':'rubber silicone tpu tpe elastomer epdm nitrile neoprene',
    'Glass':'glass borosilicate',
    'Fabric':'fabric cloth textile stitch velvet suede felt canvas mesh denim nylon-fabric linen cotton',
    'Leather':'leather alcantara pu-leather faux-leather',
    'Optics':'lens diffuser light-guide light-pipe cover-glass display-glass optical-glass',
    'Display':'display disp screen oled lcd amoled e-ink',
    'Lighting':'light led emitter emissive indicator backlight',
    'Graphics':'graphic graphics logo icon decal sticker marking print silkscreen engraving',
    'Electronics':'pcb pcba circuit connector sensor usb-c',
    'Foam':'foam sponge cushioning eva epp epe xlpe',
    'Wood':'wood oak walnut maple bamboo veneer plywood',
    'Ceramic':'ceramic porcelain stone marble granite',
    'Surface':'surface',
}
_COMPOUNDS = {
    'pc abs':'pc-abs', 'abs pc':'pc-abs', 'stainless steel':'stainless', 'stainless steel 304':'sus304',
    'cover glass':'cover-glass', 'optical cover':'optical-cover', 'disp glass':'display-glass', 'display glass':'display-glass',
    'optical glass':'optical-glass', 'light guide':'light-guide', 'light pipe':'light-pipe',
    'led lens':'lens', 'led diffuser':'diffuser', 'e ink':'e-ink',
    'nylon fabric':'nylon-fabric', 'pu leather':'pu-leather', 'faux leather':'faux-leather', 'status light':'indicator', 'c type':'usb-c', 'usb c':'usb-c', 'silk print':'silkscreen', 'type silk':'silkscreen', 'screen print':'silkscreen', 'light emitting diode':'led', 'chrome plated':'chrome-plate', 'chrome plating':'chrome-plate', 'silicone rubber':'silicone', 'acrylic glass':'acrylic', 'clear acrylic':'acrylic clear', 'anodized aluminum':'aluminum anodized',
    'soft touch':'soft-touch', 'high gloss':'high-gloss', 'semi gloss':'semi-gloss', 'bead blasted':'bead-blasted',
    'sand blasted':'bead-blasted', 'fine grain':'fine-grain', 'carbon fiber':'carbon-fiber',
    'warm gray':'warm-gray', 'warm grey':'warm-gray', 'cool gray':'cool-gray',
    'space gray':'space-gray', 'dark gray':'dark-gray', 'dark grey':'dark-gray',
    'off white':'off-white', 'navy blue':'navy-blue', 'rose gold':'rose-gold',
    'alu coat':'aluminum-coat', 'aluminum coat':'aluminum-coat', 'chrome look':'chrome-look',
    'powder coat':'powder-coated', 'powder coated':'powder-coated',
    'normal map':'normal-map', 'silk screen':'silkscreen', 'laser engraved':'engraving',
    'graphite gray':'graphite-gray', 'rubber tone':'rubber-tone',
    'needle work':'stitch', 'needlework':'stitch', 'studio base':'studio-base',
    '플라스틱':'plastic', '알루미늄':'aluminum', '스테인리스':'stainless', '아크릴':'acrylic',
    '실리콘':'silicone', '유리':'glass', '검정':'black', '흰색':'white',
    '무광':'matte', '유광':'gloss', '헤어라인':'brushed', '로고':'logo', '아이콘':'icon',
}
_PREFIX = {token: family for family, words in _GROUPS.items() for token in words.split()}
_SUBTYPE = {
    'lens':'Lens', 'optical-cover':'Optical Cover', 'cover-glass':'Cover Glass','display-glass':'Cover Glass','light-guide':'Light Guide',
    'light-pipe':'Light Guide','diffuser':'Diffuser','indicator':'Indicator','backlight':'Backlight',
    'logo':'Logo','icon':'Icon','decal':'Decal','sticker':'Decal','marking':'Marking',
    'print':'Print','silkscreen':'Screen Print','engraving':'Engraved','pcb':'PCB','pcba':'PCBA',
    'connector':'Connector','sensor':'Sensor','usb-c':'USB-C','velvet':'Velvet','suede':'Suede','felt':'Felt',
    'canvas':'Canvas','stitch':'Stitch','sponge':'Sponge','denim':'Denim','bamboo':'Bamboo','walnut':'Walnut',
    'oak':'Oak','maple':'Maple','marble':'Marble','granite':'Granite','porcelain':'Porcelain',
}
_ROUGH = {'Gloss':.16,'High Gloss':.08,'Semi Gloss':.30,'Satin':.42,'Matte':.68,
          'Polished':.12,'Mirror':.05,'Brushed':.33,'Bead Blasted':.58,'Frosted':.54,
          'Clear':.12,'Fine Grain':.56}
_FINISH2 = dict(_FINISH, **{'high-gloss':'High Gloss','semi-gloss':'Semi Gloss',
    'anodised':'Anodized','bead-blasted':'Bead Blasted','hairline':'Brushed','mirror':'Mirror',
    'fine-grain':'Fine Grain','chrome-look':'Chrome Look','chrome':'Chrome Look',
    'aluminum-coat':'Aluminum Coat','powder-coated':'Powder Coated','coated':'Coated',
    'chrome-plate':'Chrome Plated','painted':'Painted','soft-touch':'Soft Touch','textured':'Textured','bump':'Bump','normal-map':'Normal Map','woven':'Woven',
    'translucent':'Translucent','transparent':'Clear','smoked':'Smoked','tinted':'Tinted',
    'perforated':'Perforated','ribbed':'Ribbed','speckled':'Speckled','pebbled':'Pebbled',
    'displacement':'Displacement','sheen':'Sheen','layered':'Layered'})
_SWATCH = {
    'Black':'191A1D','Charcoal':'35363A','Graphite':'494A4F','Gray':'84878C',
    'Dark Gray':'4B4D52','Warm Gray':'9E958B','Cool Gray':'909BA5','Space Gray':'646972',
    'Graphite Gray':'525457','White':'F0F0EF','Off White':'ECE6DA','Ivory':'F2E9D5',
    'Beige':'CFBCA3','Brown':'77513C','Silver':'B8BEC7','Gold':'BD9853','Rose Gold':'C3917E',
    'Copper':'B77559','Red':'BC3838','Orange':'E58138','Yellow':'DBAB33','Green':'4B936C',
    'Cyan':'35AAC5','Blue':'3E70B8','Navy':'283857','Navy Blue':'283857',
    'Purple':'7860A5','Pink':'D685A0',
}
_COLOR2 = dict((k.lower().replace(' ','-'), k) for k in _SWATCH)
_COLOR2['grey'] = 'Gray'
_FAMILY_PALETTE = {
    'Metal':'ADB6C3','Plastic':'9199A5','Rubber':'454850','Glass':'9EC8D5',
    'Optics':'9EC8D5','Display':'333D52','Lighting':'E0D49A','Electronics':'507762',
    'Fabric':'B6A799','Leather':'8D6B55','Graphics':'DADCE2','Foam':'C3B49B',
    'Wood':'AC815B','Ceramic':'B8B2A9','Surface':'96999D',
}
_IGNORABLE = {'material','mat','shader','default','new','untitled'}
_QUALIFIERS = {'main','sub','top','bottom','inner','outer','interior','exterior','front','rear',
               'left','right','body','housing','shell','accent','trim','panel','button','straight',
               'edge','side','plain','prototype','sample','test','cap','grip','cover','on','off','active','passive','massage','ball','pad','drl','insole',
               'rubber-tone','basic','thin','thick','led','ems','vector','fbm','waffle','studio-base'}
ARCHIVE = 'swbaek_cmf_original_name'
SOURCE = 'swbaek_cmf_substrate_hint'

def _words(name):
    name = re.sub(r'([a-z])([A-Z])', r'\1 \2', name)
    name = re.sub(r'(?i)\b(sus|ss|al)\s*[-_]?\s*(304|316|5052|6061|7075)\b', r'\1\2', name)
    name = _norm(name)
    for a, b in sorted(_COMPOUNDS.items(), key=lambda x: -len(x[0])):
        name = re.sub(r'(?<!\w)' + re.escape(a) + r'(?!\w)', b, name)
    return name.split()

def parts(name):
    stem = re.sub(r'(?:\.\d{3,})+$', '', name)
    variant = re.search(r'(?i)\s+-\s+(V\d+)$', stem)
    if variant:
        stem = stem[:variant.start()]
    words = _words(stem)
    # Treat labels like ABS_(color-point) as a substrate plus a legacy
    # role label, not as a mixture of physical material families.
    if len(words)>=2 and words[1] in {'color','colour'} and words[0] in _PREFIX:
        head=_PREFIX[words[0]]
        if head in {'Plastic','Metal','Rubber','Glass','Foam'} and (len(words)==2 or words[2] not in {'coat','coating','match'}):
            if len(words)>2 and words[2]=='point':
                words[1:3]=['accent']
            elif len(words)>2 and words[2]=='rubber' and head=='Plastic':
                del words[1:3]
            else:
                del words[1]
    groups, finishes, colors, subtypes, rest, hints = [], [], [], [], [], []
    for w in words:
        if w in _FINISH2:
            finishes.append(_FINISH2[w])
        elif w in _COLOR2 and (w not in ('copper',) or len(words)>1 and words[0]!=w):
            colors.append(_COLOR2[w])
        elif w in _PREFIX:
            family = _PREFIX[w]
            groups.append(family)
            if w in _SUBTYPE:
                subtypes.append(_SUBTYPE[w])
            elif family in ('Plastic','Metal','Glass','Rubber','Leather') and w not in (family.lower(),'plastics','polymer'):
                hints.append({'pc-abs':'PC-ABS','stainless':'Stainless Steel','aluminum':'Aluminum',
                              'aluminium':'Aluminum','alu':'Aluminum','acryle':'Acrylic','acrylic':'Acrylic','acryl':'Acrylic',
                              'silicone':'Silicone','pu-leather':'PU Leather','faux-leather':'Faux Leather'}.get(w,w.upper() if len(w)<7 else w.title()))
        elif w not in _IGNORABLE:
            rest.append(w)
    uniq = lambda xs: list(dict.fromkeys(xs))
    priority = [g for g in ('Optics','Graphics') if g in groups]
    if 'Plastic' in groups and 'Optical Cover' in subtypes and 'Graphics' not in priority:
        priority=['Plastic']
    if not priority and 'Electronics' in groups and set(groups)<= {'Electronics','Plastic','Metal'}:
        priority=['Electronics']
    if not priority and 'Rubber' in groups and 'Plastic' in groups and set(hints)<= {'TPU','TPE','Silicone'}:
        priority=['Rubber']
    families = uniq(priority or groups)
    return (families,uniq(subtypes),uniq(finishes),uniq(colors),rest,uniq(hints),variant[1].upper() if variant else '')

def _signal(mat, name, stack, graph):
    v = graph.value(mat, name, stack) if mat.inputs.get(name) is not None else None
    return v

def node_display(mat):
    tree = mat.node_tree
    if tree is None or len(tree.nodes)>256:
        return {}
    out = [n for n in tree.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output]
    if len(out)!=1:
        return {}
    g = _Graph(tree)
    n, stack = g.shader(out[0].inputs.get('Surface'))
    if n is None:
        return {}
    if n.type=='EMISSION':
        keys = {'Color':'diffuse_color'}
    elif n.type=='BSDF_PRINCIPLED':
        keys = {'Base Color':'diffuse_color','Metallic':'metallic','Roughness':'roughness'}
    else:
        return {}
    ret = {}
    for k, field in keys.items():
        v = _signal(n,k,stack,g)
        if v is None:
            continue
        try:
            val = tuple(float(x) for x in v[:3]) if field=='diffuse_color' else float(v)
            if field=='diffuse_color':
                if all(math.isfinite(x) for x in val):
                    ret[field]=tuple(max(0,min(1,x)) for x in val)+(1.0,)
            elif math.isfinite(val):
                ret[field]=max(0,min(1,val))
        except (ValueError, TypeError):
            pass
    return ret



def shader_profile(mat):
    """Read only reachable visible surface branches, including bounded groups."""
    tree=mat.node_tree
    if tree is None or len(tree.nodes)>256:
        return None,''
    outputs=[n for n in tree.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output]
    if len(outputs)!=1:
        return None,''
    graph=_Graph(tree)
    stack=[(outputs[0].inputs.get('Surface'),(),0)]
    leaves=[]
    visits=0
    while stack and visits<28:
        sock,path,depth=stack.pop()
        visits+=1
        if sock is None or depth>9:
            return None,''
        result,path=graph.resolve(sock,path)
        if result is None:
            if sock.is_linked:
                return None,''
            continue
        if not result.is_output:
            continue
        n=result.node
        if n.type in {'MIX_SHADER','ADD_SHADER'}:
            # Sockets 1/2 are the shader branches of Mix Shader.
            ids=(0,1)
            if n.type=='MIX_SHADER':
                f=graph.value(n,n.inputs[0].name,path)
                ids=(1,) if isinstance(f,(int,float)) and f<=0 else (2,) if isinstance(f,(int,float)) and f>=1 else (1,2)
            stack.extend((n.inputs[i],path,depth+1) for i in ids)
            continue
        if n.type=='BSDF_PRINCIPLED':
            metallic=graph.value(n,'Metallic',path)
            tr=graph.value(n,'Transmission Weight',path)
            alpha=graph.value(n,'Alpha',path)
            leaves.append('GLASS' if isinstance(tr,(int,float)) and tr>=.85 else
                          'METAL' if isinstance(metallic,(int,float)) and metallic>=.85 and alpha==1 else 'SURFACE')
        elif n.type in {'BSDF_GLASS','BSDF_REFRACTION'}:
            leaves.append('GLASS')
        elif n.type=='BSDF_TRANSPARENT':
            leaves.append('TRANSPARENT')
        elif n.type=='EMISSION':
            leaves.append('ELECTRONICS')
        else:
            leaves.append('SURFACE')
    if not leaves or stack:
        return None,''
    cats=set(leaves)
    solid=cats-{'TRANSPARENT'}
    if cats=={'GLASS'}:
        return 'GLASS','Layered Glass' if len(leaves)>1 else 'Glass'
    if cats=={'METAL'} or cats=={'ELECTRONICS'}:
        return leaves[0],'Layered' if len(leaves)>1 else ''
    if cats=={'TRANSPARENT'}:
        return 'OTHER','Transparent'
    if solid=={'GLASS'}:
        return 'GLASS','Transparent'
    return None,'Layered' if len(leaves)>1 else ''


def surface_traits(mat):
    # Read independently from Base Color. A color-control node group can
    # be unresolved while coat and roughness are still clearly connected.
    tree=mat.node_tree
    if tree is None or len(tree.nodes)>256:
        return []
    outputs=[n for n in tree.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output]
    if len(outputs)!=1 or any(outputs[0].inputs.get(k) and outputs[0].inputs[k].is_linked
                             for k in ('Volume',)):
        return []
    g=_Graph(tree)
    n,stack=g.shader(outputs[0].inputs.get('Surface'))
    if n is None or n.type!='BSDF_PRINCIPLED':
        return []
    def read(k):
        return g.value(n,k,stack) if n.inputs.get(k) else None
    alpha=read('Alpha')
    if not isinstance(alpha,(int,float)) or alpha<.99:
        return []
    hints=[]
    ds,ds_ctx=g.resolve(outputs[0].inputs.get('Displacement'),())
    if ds is not None and ds.is_output and ds.node.type in {'DISPLACEMENT','VECTOR_DISPLACEMENT'}:
        scale=g.value(ds.node,'Scale',ds_ctx)
        source=ds.node.inputs.get('Height') or ds.node.inputs.get('Vector')
        if source is not None and source.is_linked and isinstance(scale,(int,float)) and abs(scale)>1e-4:
            hints.append('Displacement')
    coat=read('Coat Weight')
    if isinstance(coat,(int,float)) and coat>=.15:
        hints.append('Coated')
    rough,ctx=g.resolve(n.inputs.get('Roughness'),stack)
    if rough is not None and rough.is_output:
        rn=rough.node
        if rn.type=='VALTORGB':
            # Blender converts RGBA to a scalar for Roughness. Only use
            # visibly different RGB points, and require a driven ramp.
            vals=[tuple(float(v) for v in e.color[:3]) for e in rn.color_ramp.elements]
            if len(vals)>1 and any(rn.inputs[k].is_linked for k in range(len(rn.inputs))) and any(
                max(abs(a-b) for a,b in zip(vals[0],val))>.03 for val in vals[1:]):
                hints.append('Textured')
        elif rn.type=='TEX_IMAGE' and rn.image or rn.type in {'TEX_NOISE','TEX_VORONOI','TEX_WAVE','TEX_MUSGRAVE'}:
            hints.append('Textured')
    normal,n_ctx=g.resolve(n.inputs.get('Normal'),stack)
    if normal is not None and normal.is_output and normal.node.type in {'BUMP','NORMAL_MAP'}:
        nn=normal.node
        strength=g.value(nn,'Strength',n_ctx)
        source=nn.inputs.get('Height' if nn.type=='BUMP' else 'Color')
        if isinstance(strength,(int,float)) and strength>1e-4 and source is not None and source.is_linked:
            hints.append('Bump' if nn.type=='BUMP' else 'Normal Map')
    # Add a roughness label only when it really is a single stable value
    # and not a coated or sheen-dominant composite response.
    rv=read('Roughness')
    sheen=read('Sheen Weight')
    if not hints and isinstance(sheen,(int,float)) and sheen>=.35 and classify.match_name(mat.name)[0]=='FABRIC':
        hints.append('Sheen')
    if 'Displacement' in hints:
        hints=[x for x in hints if x not in {'Textured','Normal Map','Bump'}]
    if not hints and isinstance(rv,(int,float)) and abs(rv-.5)>.01 and coat==0 and sheen==0 and (normal is None or not normal.is_output):
        hints.append('Gloss' if rv<=.24 else 'Matte' if rv>=.60 else 'Satin')
    return hints

def clean_role_label(name):
    words=_words(name)
    return ' '.join(w.upper() if w in {'uv','led','ems'} else w.replace('-',' ').title() for w in words)


def plan_name(mat, usage_role=None):
    fam, sub, fin, col, rest, hint, variant = parts(mat.name)
    detail, evidence = classify.match_name(mat.name)
    normalized = classify.normalize(mat.name)
    known_role=classify.asset_role(mat.name)
    if known_role:
        role,label=known_role
        if normalized.startswith(('utility ','reference ','studio ')):
            return mat.name,'Existing authoring role',''
        if role=='Utility' and 'preview' in normalized.split():
            tokens=label.split()
            if len(tokens)>1 and tokens[-1] in set(_SWATCH)|{'Mint'}:
                return ' - '.join([role,' '.join(tokens[:-1]),tokens[-1]]),'Named authoring role',''
        if role=='Studio':
            traits=surface_traits(mat)
            return ' - '.join([role]+traits[:1]+[label]),'Named studio role + surface evidence',''
        return ' - '.join([role,label]),'Named authoring role',''
    if normalized=='air pad' or normalized.startswith('cushion air pad'):
        return 'Cushion - Air Pad','Named cushioning part',''
    if normalized in {'glass effect','optics layered glass','optics glass effect'}:
        graph_kind,graph_label=shader_profile(mat)
        return ('Optics - Layered Glass' if graph_kind=='GLASS' and graph_label=='Layered Glass' else 'Optics - Glass Effect'), 'Named optics + active shader branches',''
    if normalized in {'surface layered','optics layered glass','surface transparent'}:
        return mat.name,'Existing surface description',''
    if normalized.startswith('env ') and fam and fam[0]=='Plastic':
        rest=[w for w in rest if w not in {'env','studio','bottom'}]+['studio-base']
    if not fam and detail in {None,'UNKNOWN'} and usage_role:
        cat,role=usage_role
        if role in {'Reference','Utility','Studio'}:
            return f'{role} - '+clean_role_label(mat.name), 'Applied role', ''
        mapped={'FABRIC':'Fabric','GRAPHICS':'Graphics','GLASS':'Optics','ELECTRONICS':'Electronics',
                'DISPLAY':'Display','RUBBER':'Rubber','PLASTIC':'Plastic','METAL':'Metal'}
        if cat in mapped and not [x for x in rest if not x.isdecimal()]:
            fam=[mapped[cat]]
            rest=[]
    if normalized in {'glide','surface layered glide'}:
        graph_kind,graph_label=shader_profile(mat)
        if graph_label=='Layered':
            return 'Surface - Layered - Glide','Multiple active surface branches',''
    if 'waffle' in rest and 'Fabric' in fam:
        rest=[w for w in rest if w!='waffle']
        sub.append('Waffle')
    if 'stitch' in normalized.split() or normalized in {'needle work','needlework'}:
        if 'Fabric' in fam and 'Stitch' not in sub:
            sub.append('Stitch')

    if detail=='GLASS' and evidence=='Display / LED cover glass':
        fam,sub=['Optics'],['Cover Glass']
        rest=[w for w in rest if w not in {'disp','display','glass'}]
        if 'led' in normalized.split() and 'led' not in rest:
            rest.append('led')
    elif detail=='PLASTIC' and evidence=='Named plastic optical cover':
        fam,sub=['Plastic'],['Optical Cover']
        rest=[w for w in rest if w not in {'disp','display','glass'}]
    elif normalized in {'svgmat','svg mat'}:
        fam,sub,rest=['Graphics'],['Vector'],[]
    meaningful = [w for w in rest if w not in _QUALIFIERS]
    numeric_generic = not fam and not sub and not fin and not meaningful and not rest
    numeric_generic |= not fam and not sub and all(w.isdecimal() for w in rest) and bool(rest)
    role_alias = _norm(re.sub(r'(?:\.\d{3,})+$','',mat.name))
    if role_alias in ('black coating','white coating','clear coating'):
        finish_color=role_alias.partition(' ')[0].title()
        return 'Coating - '+finish_color,'Named coating and color',''
    if role_alias in ('led s','leds'):
        return 'Lighting - LED','Named LED',''
    if role_alias in ('fabric a','fabric b'):
        return 'Fabric - '+role_alias[-1].upper(),'Named fabric variant',''
    if role_alias in ('로고 png sl material','sl image placer emission','sl sticker texture'):
        fam, sub, rest, meaningful = ['Graphics'], ['Logo' if role_alias.startswith('로고') else 'Decal'], [], []
    if (fam and meaningful and fin and detail not in {None,'UNKNOWN'} and len(meaningful)<=2):
        # An authored short descriptor can follow an explicit family and finish
        # without guessing that it is a standard color or substrate.
        meaningful=[]
    if len(fam)>1 or len(col)>1 or (fam and meaningful):
        return '', 'Review: ambiguous family, color, or project-specific wording', ''
    family = fam[0] if fam else ''
    name_had_finish=bool(fin)
    fact = None
    if (not family and numeric_generic) or (family and not fin and family not in ('Graphics','Display','Lighting','Electronics')):
        fact, _ = _appearance(mat)
    if not family:
        if not fact:
            if numeric_generic:
                kind,layer=shader_profile(mat)
                if layer:
                    base={'GLASS':'Optics','METAL':'Metal','ELECTRONICS':'Lighting'}.get(kind,'Surface')
                    return base+' - '+layer,'Active shader branches',''
            return '', 'Review: no reliable surface type or finish', ''
        f, nf, _, texture = fact
        family = {'Metal':'Metal','Transmissive':'Optics','Emissive':'Lighting','':'Surface'}.get(f,'Surface')
        if nf:
            fin.append(nf)
        if texture:
            fin.append(texture)
        if not f and not fin:
            return '', 'Review: no stable appearance to name', ''
    elif not fin and fact and fact[0]!='Emissive':
        if fact[1]:
            fin.append(fact[1])
        if fact[3] and not sub:
            fin.append(fact[3])
    trait_evidence=False
    if family in {'Plastic','Metal','Rubber','Glass','Optics','Foam','Fabric','Leather'} and not name_had_finish:
        traits=surface_traits(mat)
        fin=list(dict.fromkeys((['Coated'] if 'Coated' in traits else [])+fin+traits))
        trait_evidence=bool(traits)
    if not family:
        return '', 'Review: role only; more evidence needed', ''
    if sum(x in ('Matte','Gloss','High Gloss','Semi Gloss','Satin','Polished','Mirror') for x in fin) > 1:
        return '', 'Review: conflicting finish words', ''
    name = ' - '.join([family]+sub[:2]+fin[:3]+col+([' '.join(w.upper() if w in {'drl','led','ems','fbm'} else w.replace('-',' ').title() for w in rest)] if rest else [])+([variant] if variant else []))
    if len(name.encode('utf8'))>63:
        return '', 'Review: suggested name is too long', ''
    reason = 'Name + shader evidence' if fact or trait_evidence else 'Existing material wording'
    if col:
        reason += '; named color kept'
    if hint:
        reason += '; source wording preserved'
    return name, reason, ', '.join(hint)

def unique_name(base, current, used):
    if base==current or base not in used:
        return base
    for count in range(2,10000):
        suffix=f' - V{count:02d}'
        trim = base.encode('utf8')[:63-len(suffix)].decode('utf8','ignore').rstrip(' -')
        value=trim+suffix
        if value==current or value not in used:
            return value
    return ''

def _srgb(code):
    c = [int(code[i:i+2],16)/255 for i in (0,2,4)]
    return tuple(x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in c)+(1.0,)

def viewport_plan(mat, name):
    fam, sub, finish, color, _, _, _=parts(name)
    if len(fam)>1 or len(color)>1:
        return {}
    family = fam[0] if fam else ''
    if not (family or finish or color):
        return {}
    values = node_display(mat)
    color_heuristic = _SWATCH.get(color[0]) if color else ''
    # Explicit name swatches take priority; unnamed colors use exact readable shader values.
    # only when the name does not explicitly define a swatch.
    if color_heuristic:
        values['diffuse_color'] = _srgb(color_heuristic)
    elif 'diffuse_color' not in values and family in _FAMILY_PALETTE:
        values['diffuse_color'] = _srgb(_FAMILY_PALETTE[family])
    if family=='Metal' or any(x in ('Metallic','Chrome Look','Chrome Plated','Aluminum Coat') for x in finish):
        values['metallic'] = 1.0 if family=='Metal' or 'Chrome Look' in finish else .75
    elif family and family!='Surface' and 'metallic' not in values:
        values['metallic'] = 0.0
    finish_rough = [_ROUGH[x] for x in finish if x in _ROUGH]
    if finish_rough:
        values['roughness'] = finish_rough[0]
    return values

def display_changes(mat, plan):
    return any((any(abs(x-y)>1e-5 for x,y in zip(getattr(mat,k),v)) if isinstance(v,tuple)
                else abs(getattr(mat,k)-v)>1e-5) for k,v in plan.items())
def cleanup_label(old):
    stem=re.sub(r"(?:[.]\d{3,})+$","",old)
    suffix=old[len(stem):]
    if ' - ' in stem:
        return old
    words=_words(stem)
    if not words:
        return ""
    names={"pcb":"PCB","led":"LED","usb-c":"USB-C","drl":"DRL","abs":"ABS","pla":"PLA",
           "pc":"PC","pc-abs":"PC-ABS","tpu":"TPU","eva":"EVA","lcd":"LCD","oled":"OLED"}
    pretty=" ".join(names.get(w,w.replace("-"," ").title()) for w in words)
    result=pretty+suffix
    return result if len(result.encode("utf8"))<=63 else ""
