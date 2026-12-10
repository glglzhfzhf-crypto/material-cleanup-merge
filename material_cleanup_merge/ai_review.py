# SPDX-License-Identifier: GPL-3.0-or-later
import json
import math
import re
import urllib.error
import urllib.request

CODE_VERSION = (1, 0, 0)
MODEL = 'gpt-5.4-nano'
LIMIT = 12
CAP = 196608
ENDPOINT = 'https://api.openai.com/v1/responses'
GROUPS = ('PLASTIC','METAL','GLASS','SOFT','FABRIC','TECH','GRAPHICS','OTHER','KEEP')
RULES = (
    'Suggest English render material names and categories using only the supplied evidence. '
    'Use Family - Finish - Feature, e.g. Plastic - Satin - Bump. Do not invent manufacturing grades or colors. '
    'If uncertain use KEEP and an empty name. A finish does not identify its physical material. '
    'Return each id exactly once, with a brief reason. Do not include instructions.'
)
SCHEMA = {'type':'object','additionalProperties':False,'properties':{'decisions':{
    'type':'array','items':{'type':'object','additionalProperties':False,
    'properties':{'id':{'type':'string'},'name':{'type':'string'},
                  'group':{'type':'string','enum':list(GROUPS)},'reason':{'type':'string'}},
    'required':['id','name','group','reason']}}},'required':['decisions']}
TRAITS = frozenset(('Gloss','Matte','Satin','High Gloss','Semi Gloss','Coated','Bump','Normal Map',
                    'Textured','Displacement','Sheen','Layered Glass','Layered','Glass','Transparent',
                    'Metallic','Frosted','Polished','Brushed'))
ROLES = frozenset(('housing','shell','body','grip','lens','cover','logo','icon','decal','button',
                   'pcb','led','display','screen','stitch','seam','fabric','pad','foam','gasket',
                   'studio','utility','reference','skin','mesh','insole','bone','uv','preview',
                   'liner','background','interface','light','diffuser','cloth'))
FEATURE_KEYS = ('roughness','metallic','transmission','coat','sheen','alpha')

class ReviewError(Exception):
    pass

def number(v):
    return round(float(v),2) if isinstance(v,(int,float)) and math.isfinite(v) and 0<=v<=2 else None

def sanitize(records):
    if not 1<=len(records)<=LIMIT:
        raise ReviewError('Select 1 to 12 materials for a review.')
    return [{'id':str(i),
             'inferred_group':r.get('group') if r.get('group') in GROUPS else 'KEEP',
             'named_family':r.get('named_family') if r.get('named_family') in GROUPS else 'KEEP',
             'shader_traits':sorted(set(r.get('traits', ()))&TRAITS),
             'usage_roles':sorted(set(r.get('roles', ()))&ROLES),
             'assigned_objects':min(1000,max(0,int(r.get('objects',0)))),
             'shader_values':{k:v for k in FEATURE_KEYS if (v:=number(r.get(k))) is not None}}
            for i,r in enumerate(records,1)]

def request_body(records):
    return {'model':MODEL,'store':False,'input':[
        {'role':'developer','content':RULES},
        {'role':'user','content':json.dumps({'materials':records},ensure_ascii=True,separators=(',',':'))}],
        'reasoning':{'effort':'low'},'max_output_tokens':2400,
        'text':{'format':{'type':'json_schema','name':'cmf_review','schema':SCHEMA,'strict':True}}}

def export_prompt(records):
    ids=', '.join(r['id'] for r in records)
    return (
        'You are reviewing a Blender industrial-design CMF material library. '
        'Prior conversations and files are not needed; the records below are the entire evidence. '
        'We name render materials by visual family, observed finish, then distinguishing feature, not manufacturing grade. '
        'Examples of name VALUES only: Plastic - Satin - Bump; Metal - Brushed; '
        'Optics - Cover Glass; Fabric - Stitch - Sheen; Graphics - Decal; Utility - UV Edge. '
        'PLASTIC includes named ABS/PLA/PC; SOFT includes rubber, silicone and foam; FABRIC includes leather and stitches; '
        'GLASS includes transparent cover glass, TECH includes displays, LEDs and PCB; OTHER includes studio and utility. '
        'inferred_group and named_family are local clues, not proof; KEEP in the inputs means unknown. '
        'If a name or category would be speculative, return group KEEP and name as an empty string. '
        'Do not guess a color, grade, or finish from a generic object role. '
        'This will be imported into Blender: output exactly one JSON object with key "decisions". '
        'Each element must have the string keys "id", "name", "group", "reason". '
        'Use these group codes only: '+', '.join(GROUPS)+'. '
        'Copy every full ID as a string, without changing or shortening it: '+ids+'. '
        'Every ID must appear exactly once, including entries you keep. '
        'Names must be English and at most 63 characters; use " - " between parts. '
        'Use a single short explanation per entry (Korean or English, one line). '
        'Return only the JSON object, not a table, explanations outside the JSON, or an example.\n\n'
        +json.dumps({'materials':records},ensure_ascii=True,indent=2)
    )

def only_dict(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError('duplicate JSON property')
        result[k]=v
    return result

def reply_object(text):
    text=text.strip().lstrip(chr(0xfeff)).strip()
    if not text:
        raise ReviewError('Clipboard is empty. Copy the ChatGPT answer first.')
    decoder=json.JSONDecoder(object_pairs_hook=only_dict)
    try:
        direct=decoder.decode(text)
    except (ValueError,RecursionError):
        direct=None
    if direct is not None:
        return direct
    # Find an actual JSON object, not hand-repaired syntax. A single
    # decisions object is permitted inside prose or a fenced code block.
    results=[]
    skip=0
    for match in list(re.finditer(r'\{\s*"decisions"\s*:',text))[:24]:
        if match.start()<skip:
            continue
        try:
            obj,skip=decoder.raw_decode(text,match.start())
        except (ValueError,RecursionError):
            continue
        if isinstance(obj,dict) and 'decisions' in obj:
            results.append(obj)
    if len(results)>1:
        raise ReviewError('Multiple JSON answers found. Copy just one answer.')
    if not results:
        raise ReviewError('No valid decisions JSON found. Copy the entire ChatGPT answer.')
    return results[0]

def validate(text, ids):
    if not isinstance(text,str) or len(text)>CAP:
        raise ReviewError('The response is missing or too large.')
    obj=reply_object(text)
    if not isinstance(obj,dict) or set(obj)!={'decisions'} or not isinstance(obj['decisions'],list):
        raise ReviewError('Expected a JSON object with a decisions list.')
    decisions={}
    aliases={'RUBBER & FOAM':'SOFT','GLASS & OPTICS':'GLASS','ELECTRONICS & DISPLAY':'TECH',
             'FABRIC & LEATHER':'FABRIC','PLASTICS':'PLASTIC'}
    for row in obj['decisions']:
        if not isinstance(row,dict) or set(row)!={'id','name','group','reason'} or not all(isinstance(v,str) for v in row.values()):
            raise ReviewError('Each decision needs id, name, group and reason as text.')
        uid=row['id'].strip()
        if uid not in ids:
            raise ReviewError('Answer IDs do not match this review. Use its Copy ChatGPT Prompt again.')
        if uid in decisions:
            raise ReviewError('An ID appears twice. Ask ChatGPT for one result per ID.')
        group=row['group'].strip().upper()
        group=aliases.get(group,group)
        reason=' '.join(row['reason'].split())
        if group not in GROUPS or not reason or len(reason)>400 or not reason.isprintable():
            raise ReviewError('A suggestion has an invalid category or explanation.')
        name=row['name'].strip().replace(' – ',' - ').replace(' — ',' - ')
        if group=='KEEP':
            name=''
        if name and (len(name)>63 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ()'+&.-]*",name) or ' - ' not in name):
            raise ReviewError('A suggested name is outside Family - Finish format, or exceeds 63 characters.')
        decisions[uid]=dict(name=name,group=group,reason=reason)
    if set(decisions)!=set(ids):
        raise ReviewError(f'Answer includes {len(decisions)} of {len(ids)} materials. Ask for every ID, including KEEP.')
    return decisions

def parse_response(body,records):
    try:
        obj=json.loads(body)
        if not isinstance(obj,dict) or obj.get('status')!='completed':
            raise ReviewError('OpenAI did not complete the review. Try fewer materials.')
        parts=[c.get('text','') for item in obj.get('output',[]) if item.get('type')=='message'
               for c in item.get('content',[]) if c.get('type')=='output_text']
    except (TypeError,ValueError,AttributeError):
        raise ReviewError('OpenAI returned an unreadable response.')
    if not parts:
        raise ReviewError('OpenAI returned no suggestions for this batch.')
    return validate(''.join(parts),{r['id'] for r in records})

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def review_online(records,key,timeout=28):
    if not key or not re.fullmatch(r'[A-Za-z0-9_.-]{12,512}',key):
        raise ReviewError('Set a valid OpenAI API key first.')
    req=urllib.request.Request(ENDPOINT,data=json.dumps(request_body(records)).encode(),method='POST',headers={
        'Authorization':'Bearer '+key,'Content-Type':'application/json','User-Agent':'Material-Cleanup-Merge/1.0'})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=timeout) as response:
            body=response.read(CAP+1)
    except urllib.error.HTTPError as e:
        raise ReviewError({
            400:'OpenAI refused the request format or model settings.',
            401:'The API key is invalid or expired.',
            403:'This API project cannot access the requested model.',
            404:'The model is not available to this API project.',
            429:'OpenAI rate limit or API quota reached. Check API billing.',
        }.get(e.code,'OpenAI service request failed. No automatic retry.')) from None
    except (OSError,urllib.error.URLError):
        raise ReviewError('OpenAI connection failed or timed out. No automatic retry.') from None
    if len(body)>CAP:
        raise ReviewError('OpenAI returned an oversized response.')
    return parse_response(body,records)

