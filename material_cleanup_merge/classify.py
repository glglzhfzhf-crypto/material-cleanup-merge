# SPDX-License-Identifier: GPL-3.0-or-later
"""Conservative semantic labels for product-design material names."""
import re
import unicodedata

CATEGORIES = [
    ('PLASTIC','Plastic','Thermoplastics, composites and resins'),
    ('METAL','Metal','Steel, stainless, aluminum, brass and other alloys'),
    ('GLASS','Glass & Optics','Cover glass, optical glass, and mirrors'),
    ('DISPLAY','Display','Active display panels and optical films for displays'),
    ('ELECTRONICS','Electronics & Lighting','PCB, LED, sensors and lighting components'),
    ('GRAPHICS','Graphics','Logo, icon, printing, decals and markings'),
    ('PAD','Pads & Cushioning','Pads, foam and insoles with unspecified substrate'),
    ('RUBBER','Rubber & Silicone','Elastomers, silicone and rubber'),
    ('FABRIC','Fabric & Leather','Textiles, upholstery and leather'),
    ('COATING','Coating & Finish','Paints, lacquers and coatings'),
    ('WOOD','Wood','Solid wood, veneers and boards'),
    ('CERAMIC','Ceramic & Stone','Ceramics, concrete and stone'),
    ('OTHER','Other','Paper, skin, and contextual render materials'),
    ('UNKNOWN','Unclassified','No sufficiently clear name or shader evidence'),
]

# Specific constructions outrank generic single-material names.
PRIORITY = {
    'PLASTIC': "glass filled nylon|glass filled pa|glass filled plastic|glass reinforced polymer|glass fiber reinforced plastic|glass fibre reinforced polymer|polycarbonate glass|acrylic glass|plexiglass|pmma glass|carbon fiber composite|carbon fibre composite|polyester resin|epoxy resin|fiber reinforced polymer|pc abs|abs pc|pc abs blend|유리섬유강화플라스틱|아크릴유리",
    'GLASS': "cover glass|display glass|screen glass|protective glass|camera lens glass|gorilla glass|dragontrail glass|tempered glass|sapphire glass|ceramic glass|optical glass|front glass|커버유리|강화유리|화면유리|광학유리",
    'DISPLAY': "display panel|screen panel|display film|display polarizer|lcd polarizer|oled panel|oled screen|lcd screen|electronic paper|디스플레이패널|편광필름",
    'GRAPHICS': "screen print|screen printed|silk screen|pad print|tampon print|laser engraving|laser marking|laser etched|printed logo|embossed logo|embossed icon|ui icon|power symbol|button label|paper label|legends overlay|graphic overlay|image placer|스티커인쇄|레이저각인|패드인쇄|실크인쇄",
    'ELECTRONICS': "light guide|light pipe|led diffuser|light diffuser|backlight diffuser|led lens|led strip|led module|lcd backlight|display backlight|printed circuit board|circuit board|pcb edge|pcb top|pcb side|pcb solder mask|heating element|surface mount|led backlight|wiring harness|bga package|printed circuit|라이트가이드|확산커버|도광판|확산판",
    'FABRIC': "needle work|needlework|waffle fabric|waffle knit|pillow cover|cushion cover|satin fabric|satin weave|silk satin|satin upholstery|velvet fabric|velvet upholstery|faux leather|pu leather|vegan leather|bonded leather|genuine leather|synthetic leather|microfiber suede|microfibre suede|suede upholstery|brushed fabric|knit fabric|spacer mesh|air mesh|mesh fabric|woven mesh|fabric mesh|polyester felt|seam mask|seam stitching|top stitch|top stitching|embroidery thread|sewing thread|재봉실|스티치원단|인조가죽|합성가죽|극세사원단|메쉬원단",
    'COATING': "metallic paint|chrome paint|acrylic paint|rubberized coating|rubberised coating|rubber paint|soft touch paint|soft touch coating|powder coating|powder coat|clear coat|ceramic coating|pvd coating|uv coating|epoxy coating|painted metal finish|satin nickel finish|black oxide|cerakote|enamel paint|chrome plating|zinc plating|nickel plating|velvet paint|wood stain|분체도장|분체코팅|우레탄도장|러버코팅|고무코팅|메탈릭도장|하드코팅",
    'RUBBER': "liquid silicone rubber|silicone rubber|silicone elastomer|thermoplastic elastomer|thermoplastic polyurethane|ethylene propylene rubber|rubber foam|실리콘고무|열가소성엘라스토머",
    'METAL': "stainless steel|brushed steel|spring steel|mild steel|cold rolled steel|hot rolled steel|cast iron|anodized aluminum|anodised aluminium|brushed aluminum|brushed aluminium|satin nickel|satin brass|satin steel|satin aluminum|satin aluminium|zinc alloy|die cast aluminum|metal mesh|stainless mesh|스테인리스강|알루미늄합금|아노다이징알루미늄",
    'WOOD': "natural wood|wood grain|white oak|black walnut|wood veneer|bamboo veneer|원목무늬|나무무늬",
    'CERAMIC': "sintered ceramic|zirconia ceramic|technical ceramic|engineered stone|porcelain tile|인조대리석",
}
ALIASES = {
    'PLASTIC': "plastic|plastics|polymer|polycarbonate|acrylic|acryle|acryl|polymethyl methacrylate|perspex|nylon|polyamide|acetal|delrin|polypropylene|polyethylene|polyester resin|resin|epoxy|fiberglass|fibreglass|gfrp|cfrp|frp|abs|asa|hips|pc|pmma|pp|pe|ldpe|hdpe|pet|petg|pbt|pvc|pom|pa|pla|peek|pei|pps|psu|ptfe|pfa|플라스틱|아크릴|폴리카보네이트|폴리아미드|나일론|합성수지",
    'METAL': "metal|steel|stainless|inox|aluminum|aluminium|duralumin|brass|bronze|copper|titanium|tin|silver alloy|zinc|magnesium|iron|nickel|chrome|chromium|galvanized|galvanised|anodized|anodised|sgcc|secc|spcc|sus|aisi|스테인리스|스테인레스|스텐레스|스텐|스틸|알루미늄|알미늄|황동|청동|티타늄|마그네슘|아연|주철|금속|아노다이징",
    'GLASS': "glass|optics|borosilicate|soda lime glass|fused silica|mirror glass|mirror|유리|글라스|거울",
    'DISPLAY': "display|disp|screen|oled|amoled|lcd|tft|ips display|microled|mini led display|eink|e ink|e paper|epd|polarizer|polariser|디스플레이|화면|액정|전자종이",
    'GRAPHICS': "logo|icon|graphic|svgmat|sticker|decal|label|logotype|wordmark|marking|engraving|engraved|graphics|pictogram|symbol|lettering|typography|silkscreen|watermark|barcode|qr code|qr|로고|아이콘|각인|스티커|데칼|라벨|픽토그램|마킹|심볼",
    'ELECTRONICS': "pcb|pcba|electronics|lighting|fpcb|smt|smd|capacitor|resistor|diode|transistor|sensor|battery|cell pack|connector|led|leds|backlight|lightguide|diffuser|phosphor|회로기판|기판|배터리|센서|커넥터|발광|조명|백라이트",
    'PAD': "pad|pads|padding|cushion|cushioning|insole|insoles|footbed|sponge|foam|eva|epp|epe|xlpe|패드|쿠션|인솔|깔창|스펀지|폼패드",
    'OTHER': "human skin|skin|eyeball|paper|cardboard|paperboard|infrared radiation|피부|안구|종이|판지|적외선효과",
    'RUBBER': "rubber|silicone|siloxane|silastic|elastomer|neoprene|latex|vulcanized rubber|gasket rubber|tpu|tpe|tpv|tpr|epdm|nbr|hnbr|fkm|viton|vmq|lsr|pvc rubber|고무|실리콘|실리콘젤|엘라스토머|네오프렌",
    'FABRIC': "fabric|cloth|textile|upholstery|weave|woven|knit|knitted|stitch|stitches|stitching|seam|embroidery|velvet|velour|corduroy|chenille|boucle|jacquard|tweed|twill|canvas|velveteen|silk|sateen|cotton|linen|wool|polyester|rayon|viscose|acrylic fabric|spandex|elastane|lyocell|tencel|ripstop|sherpa|faux fur|felt|fleece|denim|mesh textile|leather|suede|nubuck|nappa|alcantara|microfiber|microfibre|rPET fabric|polyester fabric|polyamide fabric|nylon fabric|패브릭|텍스타일|원단|극세사|직물|니트|벨벳|벨루어|스웨이드|알칸타라|가죽|스티치|자수|봉제|부클|트위드|펠트|린넨|면직물",
    'COATING': "paint|coating|lacquer|enamel|varnish|powdercoat|clearcoat|topcoat|primer|electroplating|plating|decal ink|도장|도색|코팅|도금|래커|바니시",
    'WOOD': "wood|plywood|veneer|timber|walnut|oak|birch|ash wood|maple|beech|teak|bamboo|mdf|hdf|particle board|원목|목재|자작나무|오크|월넛|무늬목|합판|대나무",
    'CERAMIC': "ceramic|porcelain|stoneware|terracotta|zirconia|alumina|stone|marble|granite|concrete|terrazzo|travertine|slate stone|세라믹|도자기|포세린|지르코니아|석재|대리석|화강암|콘크리트|테라조",
}
GRADES = (
    ('METAL', re.compile(r"\b(?:sus|aisi|ss|sts) (?:[1-6][0-9]{2}[a-z]{0,2})(?: |$)")),
    ('METAL', re.compile(r"\b(?:sus|aisi|ss|sts)[1-6][0-9]{2}[a-z]{0,2}\b")),
    ('METAL', re.compile(r"\b(?:al|aa) ?[1-8][0-9]{3}(?: ?t[1-9][0-9]?)?\b")),
    ('METAL', re.compile(r"\b(?:ti ?6al ?4v|p20 steel|s45c|s50c|scm ?[0-9]{3}|adc ?1[02])\b")),
    ('PLASTIC', re.compile(r"\b(?:pa ?(?:6|66|11|12|46|610|612)|p[a-z]{1,3} ?gf ?[1-6][0-9])\b")),
    ('RUBBER', re.compile(r"\b(?:tpu|tpe|epdm|nbr|fkm) ?[0-9]{2}a?\b")),
)


def normalize(name):
    n = unicodedata.normalize('NFKC', name)
    n = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', n)
    n = re.sub(r'([a-z])([A-Z])', r'\1 \2', n)
    n = re.sub(r'(?<=[A-Za-z0-9])(?=[가-힣])|(?<=[가-힣])(?=[A-Za-z0-9])', ' ', n)
    n = re.sub(r'(?:\.[0-9]{3})+$','',n)
    return ' '.join(re.findall(r'[a-z0-9]+|[가-힣]+', n.casefold()))


def compile_rules(rules):
    combined = {}
    for cat, aliases in rules.items():
        for alias in aliases.split('|'):
            token = normalize(alias)
            if not token:
                continue
            compact = token.replace(' ', '')
            variants = {token, compact} if len(compact)>=5 and ' ' in token else {token}
            for v in variants:
                combined.setdefault(v, []).append((cat, alias))
    rx = re.compile(r"(?:^|(?<= ))(" +
                    '|'.join(re.escape(x) for x in sorted(combined, key=lambda k:(-len(k),k))) +
                    r")(?= |$)")
    return rx, combined


EXPLICIT = compile_rules(PRIORITY)
GENERAL = compile_rules(ALIASES)
KOREAN = [(x,cat) for cat, words in ALIASES.items() for x in words.split('|')
          if re.fullmatch(r'[가-힣]{2,}',x)]
KOREAN_EXPLICIT = [(x,cat) for cat, words in PRIORITY.items() for x in words.split('|')
                   if re.fullmatch(r'[가-힣]{2,}',x)]


# The add-on emits "family - finish - detail". A known family in the
# first segment is stronger than an appearance word in a later segment.
FAMILY_HEADS = {
    'plastic':'PLASTIC','abs':'PLASTIC','pc':'PLASTIC','pc abs':'PLASTIC','abs pc':'PLASTIC',
    'pla':'PLASTIC','pmma':'PLASTIC','acrylic':'PLASTIC','resin':'PLASTIC','nylon':'PLASTIC',
    'polycarbonate':'PLASTIC','acryle':'PLASTIC','pom':'PLASTIC','pp':'PLASTIC','pe':'PLASTIC','petg':'PLASTIC',
    'metal':'METAL','steel':'METAL','stainless steel':'METAL','aluminum':'METAL',
    'aluminium':'METAL','brass':'METAL','copper':'METAL','titanium':'METAL','sus':'METAL',
    'rubber':'RUBBER','silicone':'RUBBER','tpu':'RUBBER','tpe':'RUBBER','elastomer':'RUBBER',
    'foam':'PAD','pad':'PAD','eva':'PAD','epp':'PAD','epe':'PAD',
    'glass':'GLASS','optics':'GLASS','display':'DISPLAY','disp':'DISPLAY',
    'electronics':'ELECTRONICS','lighting':'ELECTRONICS','led':'ELECTRONICS',
    'fabric':'FABRIC','textile':'FABRIC','leather':'FABRIC','velvet':'FABRIC',
    'graphics':'GRAPHICS','graphic':'GRAPHICS','coating':'COATING','paint':'COATING',
    'wood':'WOOD','ceramic':'CERAMIC',
}
DISPLAY_GLASS = re.compile(r'\b(?:disp|display|screen|lcd|oled|amoled|tft|led)\b')
GLASS_WORD = re.compile(r'\bglass\b')
PLASTIC_GLASS = re.compile(r'\b(?:acrylic|pmma|polycarbonate|plastic|plexi)\b')
ROLE_GRAPHICS = re.compile(r'\b(?:logo|icon|graphic|graphics|sticker|decal|svg ?mat|pictogram|wordmark|logotype|engraving|engraved)\b')
PART_HEAD = re.compile(r'\s+[-–—]\s+|_[-–—]_')



def asset_role(name):
    """Named authoring/reference roles are not production material families."""
    text=normalize(name)
    words=text.split()
    acronym={'uv':'UV','x':'X'}
    def pretty(items):
        return ' '.join(acronym.get(x,x.capitalize()) for x in items)
    if not words:
        return None
    head=words[0]
    if head in {'reference','utility','studio'}:
        return (head.title(),pretty(words[1:]))
    if (head=='env' or text in {'backdrop','cyclorama','studio floor','studio bottom'}) and not re.search(
        r'\b(?:acryl\w*|pmma|plastic|glass|steel|metal|wood)\b',text
    ):
        tail=[w for w in words if w not in {'env','studio'}]
        return ('Studio', 'Base' if tail in (['bottom'],['floor']) else pretty(tail) or 'Backdrop')
    if (head in {'arm','man','woman','human','hand','swbaek'} and
        bool(set(words)&{'skin','bone','bones','joint','joints','hand'})) or text=='eyeball':
        tail=words[:-1] if words[-1] in {'material','mat'} else words
        return ('Reference',pretty(tail))
    if text in {'x ray','xray'}:
        return ('Utility','X-Ray')
    if head=='uv' and bool(set(words)&{'edge','face','seam','mask','preview'}):
        return ('Utility',pretty(words))
    if 'preview' in words and bool(set(words)&{'perforation','perforate','uv','layout','viewport'}):
        return ('Utility',pretty(words))
    if text in {'seam mask','stitch mask'}:
        return ('Utility',pretty(words))
    return None


def match_name(name):
    if re.search(r'\.(?:png|jpe?g|webp|tiff?|svg)\s+sl\s+material(?:\.[0-9]{3})?$', name, re.I):
        return 'GRAPHICS', 'SL image material'
    text = normalize(name)
    role=asset_role(name)
    if role:
        return 'OTHER',role[0]+' role'
    if not text:
        return None, ''
    if ROLE_GRAPHICS.search(text):
        return 'GRAPHICS', 'Graphic or marking name'
    segments = PART_HEAD.split(name,maxsplit=1)
    head = normalize(segments[0])
    family = FAMILY_HEADS.get(head) if len(segments)>1 else None
    # Terms such as DISP/LED describe the assembly; explicitly named glass
    # is the transparent cover, not the screen or the light source itself.
    if GLASS_WORD.search(text) and DISPLAY_GLASS.search(text) and re.match(r'(?:acrylic|acryle|pmma|polycarbonate|plexi)\b',text):
        return 'PLASTIC', 'Named plastic optical cover'
    if (GLASS_WORD.search(text) and DISPLAY_GLASS.search(text)
            and not PLASTIC_GLASS.search(text) and family!='PLASTIC'):
        return 'GLASS', 'Display / LED cover glass'
    if family:
        return family, 'Material family: ' + segments[0].strip()
    color_match=re.match(r'(abs|pc|pla|pmma|acrylic|tpu|tpe|silicone|rubber|steel|aluminum|aluminium) (?:color|colour) (?!coat(?:ing)?\b|match\b)',text)
    if color_match:
        return FAMILY_HEADS[color_match[1]], 'Named substrate: ' + color_match[1]
    # Explicit phrases describe an assembly role or composite more precisely than constituent words.
    spec = [(len(m[1].replace(' ','')), cat, alias)
            for m in EXPLICIT[0].finditer(text) for cat, alias in EXPLICIT[1][m[1]]]
    compact_k = ''.join(re.findall(r'[가-힣]+', text))
    spec.extend((len(word),cat,word) for word,cat in KOREAN_EXPLICIT if word in compact_k)
    if spec:
        spec.sort(reverse=True)
        # A marking may mention its substrate; the role is still a graphic.
        if any(cat=='GRAPHICS' for _,cat,_ in spec):
            spec=[x for x in spec if x[1]=='GRAPHICS']
        # A display remains a display if it names the backlight.
        if any(cat=='DISPLAY' for _,cat,_ in spec):
            spec=[x for x in spec if x[1]!='ELECTRONICS']
        if len({cat for _,cat,_ in spec}) > 1:
            return 'UNKNOWN', 'Conflicting name clues'
        _, cat, alias = spec[0]
        return cat, alias

    grades = [(cat,m[0]) for cat,pat in GRADES if (m:=pat.search(text))]
    if grades:
        if len({cat for cat,_ in grades}) > 1:
            return 'UNKNOWN', 'Conflicting material grades'
        return grades[0]
    candidates = [(cat, alias) for m in GENERAL[0].finditer(text)
                  for cat, alias in GENERAL[1][m[1]]]
    candidates.extend((cat,word) for word,cat in KOREAN if word in compact_k)
    if not candidates:
        return None, ''
    if any(cat=='GRAPHICS' for cat,_ in candidates):
        candidates = [(cat,alias) for cat,alias in candidates if cat=='GRAPHICS']
    # Pads or skin are roles/fallbacks; explicit material or component clues win.
    if any(cat not in {'PAD','OTHER'} for cat,_ in candidates):
        candidates = [(cat,alias) for cat,alias in candidates if cat not in {'PAD','OTHER'}]
    elif any(cat=='PAD' for cat,_ in candidates):
        candidates = [(cat,alias) for cat,alias in candidates if cat=='PAD']
    # A paint/coating name is a finish, unless an explicit construction above resolved it.
    if any(cat=='COATING' for cat,_ in candidates):
        candidates = [(cat,alias) for cat,alias in candidates if cat=='COATING']
    # A textile name takes precedence over the polymer fiber (e.g. nylon velvet).
    if any(cat=='FABRIC' for cat,_ in candidates):
        candidates = [(cat,alias) for cat,alias in candidates if cat!='PLASTIC']
    cats = {cat for cat,_ in candidates}
    if cats=={'DISPLAY','ELECTRONICS'} and re.search(r'\b(?:disp|display|screen|lcd|oled|amoled|tft)\b',text):
        return 'DISPLAY','Active display name'
    if len(cats) != 1:
        return 'UNKNOWN', 'Conflicting name clues'
    return max(candidates, key=lambda pair:len(pair[1]))

CODE_VERSION = (1, 0, 0)
