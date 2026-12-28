"""Deterministic IFC2X3 source-local swept footprint, not net/pay quantities.

All source coordinates remain in the immutable source profile receipt.
Analytic straight shoelace and circular line-integral area, with Shapely
validity screening of dense arc segments (not used to compute area).
"""
from decimal import Decimal,localcontext
from math import hypot,isfinite,pi,sin,cos,ceil
from shapely.geometry import Polygon
TOL=1e-8

def area_register(raw):
    nodes={x[0]:x for x in raw['nodes']}
    def node(n,typ=None):
        r=nodes[n]
        if typ and r[1]!=typ:raise ValueError('Unsupported node '+r[1])
        return r[3]
    def vector(n,kind,l):
        v=node(n,kind)['Coordinates' if kind=='IFCCARTESIANPOINT' else 'DirectionRatios']
        if len(v)!=l or not all(type(x) in (float,int) and isfinite(x) and abs(x)<1e8 for x in v):raise ValueError('Invalid dimensioned coordinate')
        return tuple(v)
    def point(n,l=2):return vector(n,'IFCCARTESIANPOINT',l)
    def direction(n,l):return vector(n,'IFCDIRECTION',l)
    def positive(x):
        if type(x) not in (float,int) or not isfinite(x) or not 0<x<1e8:raise ValueError('Invalid positive geometry')
        return x
    def near(a,b):return len(a)==len(b) and all(abs(x-y)<=TOL for x,y in zip(a,b))
    def normal(v):
        d=sum(x*x for x in v)**.5
        if d<TOL:raise ValueError('Invalid zero direction')
        return tuple(x/d for x in v)
    def cross(a,b):return a[0]*b[1]-a[1]*b[0]
    def placement2(n):
        p=node(n,'IFCAXIS2PLACEMENT2D');c=point(p['Location']);u=normal(direction(p['RefDirection'],2)) if p['RefDirection'] else (1.,0.)
        return c,u,(-u[1],u[0])
    def placement3(n):
        p=node(n,'IFCAXIS2PLACEMENT3D');point(p['Location'],3)
        axis=normal(direction(p['Axis'],3)) if p['Axis'] else (0.,0.,1.)
        ref=normal(direction(p['RefDirection'],3)) if p['RefDirection'] else (1.,0.,0.)
        if abs(abs(axis[2])-1)>TOL or abs(ref[2])>TOL:raise ValueError('Non-horizontal source placement')
    def chain(n):
        used=set()
        while n:
            if n in used or len(used)>30:raise ValueError('Invalid placement chain')
            used.add(n);p=node(n,'IFCLOCALPLACEMENT');placement3(p['RelativePlacement']);n=p['PlacementRelTo']
    units=node(raw['unit_step'],'IFCUNITASSIGNMENT')['Units']
    by={}
    for u in units:
        a=node(u);k=a.get('UnitType')
        if k in by:raise ValueError('Ambiguous project units')
        by[k]=(u,a)
    for k,name in [('LENGTHUNIT','METRE'),('AREAUNIT','SQUARE_METRE')]:
        i,a=by[k]
        if nodes[i][1]!='IFCSIUNIT' or a['Prefix'] is not None or a['Name']!=name:raise ValueError('Only source SI metre and square metre scope qualified')
    angle_i,angle=by['PLANEANGLEUNIT']
    if nodes[angle_i][1]=='IFCSIUNIT' and angle['Name']=='RADIAN' and angle['Prefix'] is None:angle_factor=1.
    elif nodes[angle_i][1]=='IFCCONVERSIONBASEDUNIT' and angle['Name']=='DEGREE':
        factor=node(angle['ConversionFactor'],'IFCMEASUREWITHUNIT')
        target=node(factor['UnitComponent'],'IFCSIUNIT')
        literal=factor['ValueComponent']
        if target['Name']!='RADIAN' or target['Prefix'] or not isinstance(literal,list) or abs(literal[1]-pi/180)>1e-12:raise ValueError('Unsupported angle unit factor')
        angle_factor=literal[1]
    else:raise ValueError('Unsupported angle unit')
    def line_integral(pts):
        return sum(cross((Decimal(str(a[0])),Decimal(str(a[1]))),(Decimal(str(b[0])),Decimal(str(b[1])))) for a,b in zip(pts,pts[1:]))
    budget=[0]
    def spend(n):
        budget[0]+=n
        if budget[0]>100000:raise ValueError('Aggregate source geometry evaluation budget reached')
    def curve(n):
        kind=nodes[n][1];a=node(n)
        if kind=='IFCPOLYLINE':
            pts=[point(x) for x in a['Points']]
            if not 2<=len(pts)<=10000:raise ValueError('Invalid source polyline size')
            spend(len(pts))
            return pts,line_integral(pts),False
        if kind=='IFCTRIMMEDCURVE':
            if a['MasterRepresentation']!='PARAMETER' or a['SenseAgreement'] is not True or any(len(a[k])!=1 or a[k][0][0]!='IFCPARAMETERVALUE' for k in ('Trim1','Trim2')):raise ValueError('Unsupported circle trim representation')
            circle=node(a['BasisCurve'],'IFCCIRCLE');r=positive(circle['Radius']);c,u,v=placement2(circle['Position'])
            t1=a['Trim1'][0][1]*angle_factor;t2=a['Trim2'][0][1]*angle_factor
            delta=(t2-t1)%(2*pi)
            if not 0<delta<2*pi:raise ValueError('Invalid or full circle trim')
            f=lambda t:(c[0]+r*(u[0]*cos(t)+v[0]*sin(t)),c[1]+r*(u[1]*cos(t)+v[1]*sin(t)))
            count=max(2,ceil(delta/0.003));spend(count+1);pts=[f(t1+delta*i/count) for i in range(count+1)]
            first,last=pts[0],pts[-1]
            integ=cross(c,(last[0]-first[0],last[1]-first[1]))+r*r*delta
            return pts,Decimal(str(integ)),True
        if kind=='IFCCOMPOSITECURVE':
            if a['SelfIntersect'] not in (False,'F'):raise ValueError('Unverified composite intersection state')
            pts=[];total=Decimal(0);curved=False
            for sid in a['Segments']:
                sg=node(sid,'IFCCOMPOSITECURVESEGMENT')
                if sg['Transition'] not in ('CONTINUOUS','CONTSAMEGRADIENT','CONTSAMEGRADIENTSAMECURVATURE'):raise ValueError('Composite curve not continuous')
                child=sg['ParentCurve']
                if nodes[child][1]=='IFCCOMPOSITECURVE':raise ValueError('Nested composite unsupported')
                part,val,cur=curve(child)
                if sg['SameSense'] is False:part.reverse();val=-val
                elif sg['SameSense'] is not True:raise ValueError('Unknown curve sense')
                if pts and not near(pts[-1],part[0]):raise ValueError('Non-contiguous source curve edges')
                pts.extend(part[1:] if pts else part);total+=val;curved|=cur
                if len(pts)>10000:raise ValueError('Composite curve evaluation budget reached')
            return pts,total,curved
        raise ValueError('Unsupported profile curve '+kind)
    def ring(n):
        pts,total,cur=curve(n)
        if len(pts)<4 or not near(pts[0],pts[-1]):raise ValueError('Open profile source boundary')
        # Only near-equal source endpoints accepted; no repair or closure inference.
        total+=line_integral([pts[-1],pts[0]])
        return pts[:-1],abs(total)/2,cur
    def profile(s):
        if s['placement_step'] is None:raise ValueError('Missing exact space placement')
        chain(s['placement_step'])
        rep=node(s['representation_step'],'IFCPRODUCTDEFINITIONSHAPE')
        ids=[i for i in rep['Representations'] if node(i).get('RepresentationIdentifier')=='Body']
        if len(ids)!=1:raise ValueError('Unique source Body required')
        body=node(ids[0],'IFCSHAPEREPRESENTATION')
        if body['RepresentationType']!='SweptSolid' or len(body['Items'])!=1:raise ValueError('Single authored swept solid required')
        sid=body['Items'][0];solid=node(sid,'IFCEXTRUDEDAREASOLID')
        placement3(solid['Position']);positive(solid['Depth'])
        ext=normal(direction(solid['ExtrudedDirection'],3))
        if abs(abs(ext[2])-1)>TOL:raise ValueError('Non-vertical extrusion')
        pid=solid['SweptArea'];p=node(pid);kind=nodes[pid][1]
        if p['ProfileType']!='AREA':raise ValueError('Not an authored area profile')
        if kind=='IFCRECTANGLEPROFILEDEF':
            placement2(p['Position']);a=Decimal(str(positive(p['XDim'])))*Decimal(str(positive(p['YDim'])));outer=a;voids=Decimal(0);curved=False
        elif kind in ('IFCARBITRARYCLOSEDPROFILEDEF','IFCARBITRARYPROFILEDEFWITHVOIDS'):
            outer_pts,outer,curved=ring(p['OuterCurve']);holes=[];voids=Decimal(0)
            for h in p.get('InnerCurves',[]):
                hp,ha,hc=ring(h);holes.append(hp);voids+=ha;curved|=hc
            poly=Polygon(outer_pts,holes)
            if not poly.is_valid or poly.is_empty or poly.area<=0:raise ValueError('Self-intersection or invalid void geometry; no repair')
            a=outer-voids
            # Independent numerical polygon cross-check, looser for curved arcs
            # because densification approximates the circular boundary.
            if abs(float(a)-poly.area)>max(0.002 if curved else 0.0000001, float(a)*1e-9):raise ValueError('Analytic and polygon validity area disagree')
        else:raise ValueError('Unsupported profile '+kind)
        if a<=0:raise ValueError('Nonpositive swept profile area')
        return {'status':'SOURCE_GEOMETRY_MEASURED_DRAFT','profile_type':kind,'profile_step':pid,'solid_step':sid,'outer_m2':str(outer),'voids_m2':str(voids),'profile_area_m2':str(a),'curved':curved}
    out=[]
    for s in raw['spaces']:
        quantities=[]
        for rel,qs in s['quantity_links']:
            q=node(qs,'IFCELEMENTQUANTITY')
            for v in q['Quantities']:
                a=node(v)
                if q['Name']=='GSA Space Areas' and a.get('Name')=='GSA BIM Area':
                    u=by['AREAUNIT'][0] if a.get('Unit') is None else a['Unit'];un=node(u)
                    quantities.append({'relation_step':rel,'set_step':qs,'quantity_step':v,'literal':a.get('AreaValue'),'unit_step':u,
                                       'unit':'m2' if nodes[u][1]=='IFCSIUNIT' and un.get('Name')=='SQUARE_METRE' and un.get('Prefix') is None else None})
        try:
            with localcontext() as ctx:
                ctx.prec=60
                res=profile(s)
        except (ValueError,KeyError,TypeError,ArithmeticError) as e:res={'status':'HOLD_UNSUPPORTED_SOURCE_GEOMETRY','reason':str(e),'profile_area_m2':None}
        out.append({'guid':s['guid'],'room':s['name'],'space_step':s['step'],'gsa_source_quantities':quantities,**res})
    return out
