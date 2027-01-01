import sys, csv, os
from pathlib import Path
import pymupdf as fitz
from collections import defaultdict

HERE=Path(__file__).resolve().parent
PDF=HERE.parents[1] / 'Albalawi_2026_RDQ_receiver_driven_ARQ.pdf'
doc=fitz.open(PDF)
rows=[]

def add(section,protocol,scenario,ber,threshold,metric,value,sd,source,quality):
    rows.append(dict(section=section,protocol=protocol,scenario=scenario,ber=ber,threshold=threshold,
                     metric=metric,value=value,sd=sd,source=source,quality=quality))

def fmt(v, nd):
    if v is None: return ''
    return f'{v:.{nd}f}'.rstrip('0').rstrip('.') if '.' in f'{v:.{nd}f}' else f'{v:.{nd}f}'

# ---------- exact tables ----------
# Table 2
t2=[
 ('no-loss','RDQ',None,0,100.00,1.011),
 ('no-loss','SACK',None,0,100.00,1.011),
 ('no-loss','TCP',None,0,100.00,1.011),
 ('data-loss','RDQ',66,0,100.00,1.069),
 ('data-loss','SACK',66,0,100.00,1.069),
 ('data-loss','TCP',66,0,100.00,1.076),
 ('retransmission-loss','RDQ',64,0,100.00,1.071),
 ('retransmission-loss','SACK',934,6144,95.24,1.270),
 ('retransmission-loss','TCP',934,88064,58.82,1.661),
]
for scen,prot,rec,spur,eff,el in t2:
    src='Table 2 p.15'
    if rec is not None: add('6.2',prot,scen,'','', 'recovery_ms',rec,'',src,'reported')
    add('6.2',prot,scen,'','', 'duplicate_bytes',spur,'',src,'reported')
    add('6.2',prot,scen,'','', 'efficiency_pct',eff,'',src,'reported')
    add('6.2',prot,scen,'','', 'elapsed_s',el,'',src,'reported')

# Table 3
bers=['1e-8','1e-7','1e-6','1e-5','1e-4','1e-3']
t3={
 'RDQ':[(9.4853,0.00067),(9.46754,0.00295),(9.30589,0.00640),(8.13821,0.01244),(2.25261,0.02002),(0.0,0.0)],
 'SACK':[(9.48528,0.00064),(9.46407,0.00687),(9.17905,0.03331),(3.59112,0.25108),(0.02341,0.02244),(0.0,0.0)],
 'TCP':[(9.48038,0.00225),(9.42188,0.00946),(7.54572,0.20653),(0.80644,0.09000),(0.00843,0.01011),(0.0,0.0)],
}
for prot,arr in t3.items():
    for b,(m,sd) in zip(bers,arr):
        add('6.3',prot,'stream',b,'','goodput_mbps',m,sd,'Table 3 p.17','reported_mean_sd')
# Table 4
t4={
 'RDQ':[(100,0),(100,0),(100,0),(100,0),(100,0),(0,0)],
 'SACK':[(100,0),(99.97757,.03548),(99.38403,.04885),(97.74818,.37339),(100,0),(0,0)],
 'TCP':[(100,0),(99.99915,.00179),(83.81700,1.33465),(51.29169,3.58123),(28.22252,26.98202),(0,0)],
}
for prot,arr in t4.items():
    for b,(m,sd) in zip(bers,arr):
        add('6.3',prot,'stream',b,'','efficiency_pct',m,sd,'Table 4 p.18','reported_mean_sd')
# Table 6
t6=[
 ('none','aggressive',1,0.965521,0,0,3610500),
 ('none','default',3,0.965521,0,0,3610500),
 ('none','conservative',4,0.965521,0,0,3610500),
 ('mild','aggressive',1,0.935837,72,0,3499500),
 ('mild','default',3,0.964718,0,0,3607500),
 ('mild','conservative',4,0.964718,0,0,3607500),
 ('severe','aggressive',1,0.901340,160,0,3370500),
 ('severe','default',3,0.902142,158,0,3373500),
 ('severe','conservative',4,0.903345,155,0,3378000),
]
for scen,level,thr,tp,seg,rto,by in t6:
    src='Table 6 p.21'
    add('6.5','RDQ',scen,'',thr,'throughput_mbps',tp,'',src,'reported')
    add('6.5','RDQ',scen,'',thr,'spurious_segments',seg,'',src,'reported')
    add('6.5','RDQ',scen,'',thr,'rto_count',rto,'',src,'reported')
    add('6.5','RDQ',scen,'',thr,'delivered_bytes',by,'',src,'reported')

# ---------- vector helpers ----------
def get_drawings(pno): return doc[pno-1].get_drawings()
def fit_axis(pts):
    # least squares value = a + b*y
    ys=[p[0] for p in pts]; vs=[p[1] for p in pts]
    n=len(ys); my=sum(ys)/n; mv=sum(vs)/n
    b=sum((y-my)*(v-mv) for y,v in zip(ys,vs))/sum((y-my)**2 for y in ys)
    a=mv-b*my
    return lambda y: a+b*y
def val(axis,y): return axis(y)
def tol_color(c1,c2,t=0.03): return c1 and c2 and all(abs(a-b)<t for a,b in zip(c1,c2))
COL={'RDQ':(0.0,0.4,0.0),'SACK':(0.0,0.0,0.6),'TCP':(0.6,0.0,0.0)}

def caps_for(dr, color, xs, ymin, ymax, capmin=2.5, capmax=5.6, cx_tol=2.0, color_tol=0.03):
    by=defaultdict(list)
    for d in dr:
        r=d['rect']; c=d.get('color')
        if d['type'] == 's' and tol_color(c,color,color_tol) and r.y0>=ymin and r.y1<=ymax:
            for it in d['items']:
                if it[0]=='l':
                    p1,p2=it[1],it[2]
                    if abs(p1.y-p2.y)<0.05 and capmin<abs(p2.x-p1.x)<capmax:
                        cx=(p1.x+p2.x)/2; yy=(p1.y+p2.y)/2
                        js=[j for j,xc in enumerate(xs) if abs(cx-xc)<cx_tol]
                        if js: by[js[0]].append(yy)
    return {j:sorted(set(round(y,2) for y in v)) for j,v in by.items()}

def sd_from_caps(caps, axis, threshold, min_span=0.0):
    if len(caps)>=2 and (max(caps)-min(caps))>=min_span:
        vs=[axis(y) for y in caps]
        sd=(max(vs)-min(vs))/2
        if sd>=threshold: return sd
    return None

# ---------- Figure 8 ----------
dr=get_drawings(18)
ax8l=fit_axis([(610.53,0),(564.1,20),(517.6,40),(471.1,60)])
ax8r=fit_axis([(610.53,0),(602.8,500),(579.5,2000),(548.6,4000),(517.6,6000),(486.6,8000)])
# bar fill drawings and centers in order 6 BER categories
fig8spec={
 'rto':[
   ('RDQ',10,[200.3,224.8,249.2,273.7,298.1,322.6],ax8l,COL['RDQ'],0.021),
   ('SACK',35,[207.4,231.9,256.3,280.8,305.2,329.7],ax8l,COL['SACK'],0.021),
   ('TCP',60,[214.5,239.0,263.4,287.9,312.3,336.8],ax8l,COL['TCP'],0.021)],
 'spur':[
   ('RDQ',93,[408.6,433.1,457.5,482.0,506.4,530.9],ax8r,COL['RDQ'],3.0),
   ('SACK',118,[415.7,440.2,464.6,489.1,513.5,538.0],ax8r,COL['SACK'],3.0),
   ('TCP',143,[422.8,447.3,471.7,496.2,520.6,545.1],ax8r,COL['TCP'],3.0)],
}
for metric,specs in fig8spec.items():
    for prot,idx,xs,axis,col,sdthr in specs:
        rects=[]
        for it in dr[idx]['items']:
            if it[0]=='re':
                r=it[1]; rects.append((r.x0,r.y0,r.x1,r.y1))
        assert len(rects)==6,(metric,prot,len(rects))
        caps=caps_for(dr,col,xs,460,620)
        for i,(b,rect) in enumerate(zip(bers,rects)):
            top=rect[1]; base=610.53
            v=axis(top)  # value at bar top
            if v<0.05: v=0.0
            sd=sd_from_caps(caps.get(i,[]),axis,sdthr,1.0) if metric=='rto' else sd_from_caps(caps.get(i,[]),axis,sdthr,1.0)
            src='Figure 8 p.18'
            q='digitized_from_vector' if sd is None else 'digitized_errorbar_as_sd'
            add('6.3',prot,'stream',b,'',('rto_count' if metric=='rto' else 'spurious_segments'),
                round(v,2 if metric=='rto' else 1), (round(sd,2) if sd is not None else ''),src,q)

# ---------- Figure 9 ----------
dr=get_drawings(19)
ax9=fit_axis([(232.3,0),(193.9,25),(155.5,50),(117.1,75),(78.7,100)])
# fills 7 red(TCP),8 blue(SACK),9 green(RDQ)
fig9={}
for prot,idx in [('RDQ',9),('SACK',8),('TCP',7)]:
    rects=[]
    for it in dr[idx]['items']:
        if it[0]=='re':
            r=it[1]; rects.append((r.x0,r.y0,r.x1,r.y1))
    fig9[prot]=rects
# each has 5 rects for BER 1e-8..1e-4
for i,b in enumerate(bers[:5]):
    heights={}
    for prot in ['RDQ','SACK','TCP']:
        r=fig9[prot][i]
        heights[prot]=ax9(r[1])-ax9(r[3])  # top value - bottom value
    tot=sum(heights.values())
    for prot in ['RDQ','SACK','TCP']:
        pct=heights[prot]/tot*100
        add('6.3',prot,'stream',b,'','received_bytes_share_pct',round(pct,1),'','Figure 9 p.19','digitized_from_vector')

# ---------- Figure 10 ----------
dr=get_drawings(20)
ax10g=fit_axis([(217.1,0),(189.2,2),(161.3,4),(133.4,6),(105.6,8),(77.7,10)])
ax10t=fit_axis([(217.1,0),(177.3,20),(137.4,40),(97.6,60)])
fig10={
 'goodput_mbps':{'axis':ax10g,'xs':[209.7,234.2,258.6,283.1,307.5,332.0],
    'lines':{'RDQ':7,'SACK':32,'TCP':57},'thr':0.01,'nd':3},
 'elapsed_s':{'axis':ax10t,'xs':[418.0,442.5,466.9,491.4,515.8,540.3],
    'lines':{'RDQ':105,'SACK':130,'TCP':155},'thr':0.1,'nd':2},
}
for metric,spec in fig10.items():
    axis=spec['axis']; xs=spec['xs']
    for prot,idx in spec['lines'].items():
        d=dr[idx]; pts=[]
        for it in d['items']:
            if it[0]=='c':
                for p in (it[1],it[4]): pts.append((p.x,p.y))
            elif it[0]=='l':
                for p in (it[1],it[2]): pts.append((p.x,p.y))
        ys={}
        for px,py in pts:
            for j,xc in enumerate(xs):
                if abs(px-xc)<0.15: ys.setdefault(j,[]).append(round(py,2))
        assert len(ys)==6,(metric,prot,ys)
        caps=caps_for(dr,COL[prot],xs,70,220)
        for i,b in enumerate(bers):
            yy=ys[i][0]
            v=axis(yy)
            if v<0.001: v=0.0
            sd=sd_from_caps(caps.get(i,[]),axis,spec['thr'],0.8)
            q='digitized_from_vector' if sd is None else 'digitized_errorbar_as_sd'
            add('6.4',prot,'file',b,'',metric,round(v,spec['nd']),
                (round(sd,spec['nd']) if sd is not None else ''),'Figure 10 p.20',q)

# ---------- Figure 11 ----------
dr=get_drawings(20)
ax11rto=fit_axis([(436.0,0),(392.4,20),(348.8,40),(305.1,60)])
# caps colors differ from series colors for RTO panel
caps_cols={'RDQ':(0.0,0.0,1.0),'SACK':(1.0,0.0,0.0),'TCP':(0.45,0.3,0.15)}
rto_specs={
 'RDQ':(209,[112.2,142.1,172.0,201.9,231.9,261.8]),
 'SACK':(234,[119.2,149.2,179.1,209.0,238.9,268.9]),
 'TCP':(259,[126.3,156.3,186.2,216.1,246.0,276.0]),
}
for prot,(idx,xs) in rto_specs.items():
    rects=[]
    for it in dr[idx]['items']:
        if it[0]=='re':
            r=it[1]; rects.append((r.x0,r.y0,r.x1,r.y1))
    assert len(rects)==6
    caps=caps_for(dr,caps_cols[prot],xs,300,440,color_tol=0.06)
    for i,b in enumerate(bers):
        v=ax11rto(rects[i][1])
        if v<0.05: v=0.0
        sd=sd_from_caps(caps.get(i,[]),ax11rto,0.2,1.0)
        q='digitized_from_vector' if sd is None else 'digitized_errorbar_as_sd'
        add('6.4',prot,'file',b,'','rto_count',round(v,1),
            (round(sd,1) if sd is not None else ''),'Figure 11 p.20',q)

# bytes panels
ax11b={
 'RDQ':fit_axis([(425.1,0),(388.8,2e6),(352.4,4e6),(316.0,6e6)]),
 'SACK':fit_axis([(626.9,0),(591.5,2e6),(556.2,4e6),(520.8,6e6)]),
 'TCP':fit_axis([(626.9,0),(578.2,5e6),(529.5,1e7)]),
}
# original fill indices, duplicate fill indices; axes x tick centers
bytes_specs={
 'RDQ':{'orig':292,'dup':None,'ax':ax11b['RDQ'],'ticks':[361.5,391.4,421.3,451.2,481.2,511.1]},
 'SACK':{'orig':301,'dup':300,'ax':ax11b['SACK'],'ticks':[119.2,149.2,179.1,209.0,238.9,268.9]},
 'TCP':{'orig':310,'dup':309,'ax':ax11b['TCP'],'ticks':[361.5,391.4,421.3,451.2,481.2,511.1]},
}
def rects_by_x(dr_idx, ticks):
    out={}
    for it in dr[dr_idx]['items']:
        if it[0]!='re': continue
        r=it[1]; cx=(r.x0+r.x1)/2
        js=[j for j,xc in enumerate(ticks) if abs(cx-xc)<3]
        if js:
            # stacked rect starts at some y0 and ends y1; bottom is y1 (larger y)
            out[js[0]]=(r.y0,r.y1)
    return out
for prot,spec in bytes_specs.items():
    ticks=spec['ticks']; ax=spec['ax']
    orig=rects_by_x(spec['orig'],ticks)
    dup=rects_by_x(spec['dup'],ticks) if spec['dup'] else {}
    for i,b in enumerate(bers):
        # original is lower stacked bar: its top = boundary with duplicate/zero line; value = axis(top)-axis(bottom0); using y bottom from rect
        if i in orig:
            y0,y1=orig[i]
            # original height from baseline y1 to top y0
            v=ax(y0)-ax(y1)
            v=max(v,0)
            dv=v
        else:
            dv=0.0
        if i in dup:
            y0,y1=dup[i]
            vd=ax(y0)-ax(y1)
            vd=max(vd,0)
        else:
            vd=0.0
        add('6.4',prot,'file',b,'','delivered_bytes',int(round(dv,-4)),'','Figure 11 p.20','digitized_from_vector')
        add('6.4',prot,'file',b,'','duplicate_bytes',int(round(vd,-4)),'','Figure 11 p.20','digitized_from_vector')

with open(HERE / 'paper.csv','w',newline='') as f:
    w=csv.DictWriter(f,fieldnames=['section','protocol','scenario','ber','threshold','metric','value','sd','source','quality'])
    w.writeheader(); w.writerows(rows)
print('rows',len(rows))
print('wrote', HERE / 'paper.csv')
