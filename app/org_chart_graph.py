"""Bounded directed graphs from native PDF node boxes, lines and arrowheads."""
import re
from math import hypot

PERSON=re.compile(r'\b(?:Dr|Mr|Ms|Mrs|Prof)\.\s+[A-Z][\w\'-]*(?:\s+(?:[A-Z]\.|[A-Z][\w\'-]*)){0,5}')


def distance(point,a,b):
    dx,dy=b[0]-a[0],b[1]-a[1];length=dx*dx+dy*dy
    t=max(0,min(1,((point[0]-a[0])*dx+(point[1]-a[1])*dy)/length)) if length else 0
    return hypot(point[0]-a[0]-t*dx,point[1]-a[1]-t*dy)


def edge_text(parent,child):return parent['name']+' -> '+child['name']


def extract_chart(drawings,blocks):
    empty={'nodes':[],'edges':[],'complete':False,'unresolved_arrows':0,'method':'native_vector_connectors_v1'}
    if len(drawings)>1500 or len(blocks)>256:return empty
    nodes=[];lines=[];arrows=[]
    for seq,drawing in enumerate(drawings):
        items=drawing.get('items',[]);rect=drawing.get('rect')
        if rect and rect[2]-rect[0]>=40 and rect[3]-rect[1]>=20 and 'f' in drawing.get('type',''):
            inside=[]
            for block in blocks:
                box=block['bbox'];x=(box[0]+box[2])/2;y=(box[1]+box[3])/2
                if rect[0]<=x<=rect[2] and rect[1]-2<=y<=rect[3]+2:inside.append(block)
            inside.sort(key=lambda b:(b['bbox'][1],b['bbox'][0]))
            text='\n'.join(b['text'].strip() for b in inside);person=PERSON.search(text)
            if person and text[:person.start()].strip():
                nodes.append({'id':'n'+str(len(nodes)),'name':person[0].strip(),
                              'role':' '.join(text[:person.start()].split()),'bbox':list(rect),'drawing':seq})
        if drawing.get('type')=='s':
            for item in items:
                if item[0]=='l':
                    a,b=tuple(item[1]),tuple(item[2])
                    if abs(a[0]-b[0])<.1 or abs(a[1]-b[1])<.1:lines.append((a,b,seq))
        if 'f' in drawing.get('type','') and len(items)==3 and all(item[0]=='l' for item in items):
            vertices=list(dict.fromkeys(tuple(point) for item in items for point in item[1:3]))
            if len(vertices)!=3:continue
            if max(hypot(a[0]-b[0],a[1]-b[1]) for a in vertices for b in vertices)>25:continue
            for tip in vertices:
                base=[p for p in vertices if p!=tip]
                if (abs(base[0][0]-base[1][0])<.1 and abs(tip[0]-base[0][0])>1) or (abs(base[0][1]-base[1][1])<.1 and abs(tip[1]-base[0][1])>1):
                    arrows.append((tip,((base[0][0]+base[1][0])/2,(base[0][1]+base[1][1])/2),seq));break
    if len(nodes)<2 or not arrows or len(lines)>1000:return {**empty,'nodes':nodes}
    # Connected orthogonal segments, including T junctions. Ambiguous crossings
    # that join multiple possible source boxes are rejected below.
    parents=list(range(len(lines)))
    def find(i):
        while parents[i]!=i:parents[i]=parents[parents[i]];i=parents[i]
        return i
    for i,(a,b,_) in enumerate(lines):
        for j in range(i):
            c,d,_=lines[j]
            touching=min(distance(a,c,d),distance(b,c,d),distance(c,a,b),distance(d,a,b))<=1
            cross=(min(a[0],b[0])<=c[0]<=max(a[0],b[0]) and min(c[1],d[1])<=a[1]<=max(c[1],d[1]) and abs(a[1]-b[1])<.1 and abs(c[0]-d[0])<.1)
            cross=cross or (min(c[0],d[0])<=a[0]<=max(c[0],d[0]) and min(a[1],b[1])<=c[1]<=max(a[1],b[1]) and abs(c[1]-d[1])<.1 and abs(a[0]-b[0])<.1)
            if touching or cross:parents[find(i)]=find(j)
    groups={}
    for i,line in enumerate(lines):groups.setdefault(find(i),[]).append(line)
    def touches(point,node):
        x0,y0,x1,y1=node['bbox'];x,y=point
        return x0-1<=x<=x1+1 and y0-1<=y<=y1+1 and min(abs(x-x0),abs(x-x1),abs(y-y0),abs(y-y1))<=1
    edges=[];unresolved=0;details=[];incomplete=set()
    for tip,tail,seq in arrows:
        targets=[n for n in nodes if touches(tip,n)]
        components=[group for group in groups.values() if any(distance(tail,a,b)<=2 for a,b,_ in group)]
        if len(targets)!=1 or len(components)!=1:
            possible=[n['id'] for n in nodes if components and any(touches(p,n) for a,b,_ in components[0] for p in (a,b))]
            incomplete.update(possible or ['*'])
            unresolved+=1;details.append({'arrow':seq,'tip':tip,'targets':[n['name'] for n in targets],'components':len(components)});continue
        group=components[0];sources=[n for n in nodes if n!=targets[0] and any(touches(p,n) for a,b,_ in group for p in (a,b))]
        if len(sources)!=1:
            incomplete.update([n['id'] for n in sources] or ['*'])
            unresolved+=1;details.append({'arrow':seq,'tip':tip,'sources':[n['name'] for n in sources]});continue
        parent,child=sources[0],targets[0]
        edges.append({'parent':parent['id'],'child':child['id'],'arrow_drawing':seq,
                      'connector_drawings':sorted({line[2] for line in group}),'text':edge_text(parent,child)})
    return {'nodes':nodes,'edges':edges,'complete':bool(edges) and unresolved==0,
            'unresolved_arrows':unresolved,'unresolved_details':details,'incomplete_parents':sorted(incomplete),'method':'native_vector_connectors_v1'}


def segment_for(page):
    blocks=[{'bbox':list(b[:4]),'text':b[4]} for b in page.get_text('blocks',sort=True) if len(b)<7 or b[6]==0]
    graph=extract_chart(page.get_drawings(),blocks)
    if not graph['edges']:return None
    return {'kind':'org_chart','text':'\n'.join(edge['text'] for edge in graph['edges']),
            'graph':graph,'method':graph['method'],'coordinate_space':'pdf_points'}
