// Thin parallel panes. The catalogue continues to describe the outer pane's
// mid-plane. The optical thickness and gap do not change the annotation mesh.
float dielectric(float cosAir,float cosGlass){
    const float ior=1.52;
    float rs=(cosAir-ior*cosGlass)/(cosAir+ior*cosGlass);
    float rp=(ior*cosAir-cosGlass)/(ior*cosAir+cosGlass);
    return .5*(rs*rs+rp*rp);
}

float3 reflectedWorld(float3 origin,float3 direction,inout uint seed){
    float3 gain=1;
    // A second pane can be visible in the corner of a projecting window.
    [loop] for(int depth=0;depth<3;depth++){
        Hit h=trace(origin,direction,100,false);
        if(h.id<0){
            float3 sky=outside(origin,direction);
            float angle2=dot(direction-Sun,direction-Sun);
            float disc=1-smoothstep(.000018,.000026,angle2);
            float halo=.40*exp(-angle2*480)+3*exp(-angle2*6200);
            return gain*(sky+float3(1,.94,.82)*(180*disc+halo)*(1-Climate.z));
        }
        Solid other=Shapes[h.id];
        float3 p=origin+h.t*direction;
        if(other.kind!=2) return gain*surface(other,p,h,direction,seed);
        float c=saturate(-dot(direction,h.normal));
        gain*=lerp(float3(.16,.19,.21),1,pow(1-c,5));
        direction=reflect(direction,h.normal);
        origin=p+h.normal*.0007;
    }
    return gain*outside(origin,direction);
}

#ifdef OFFICE_INTERIOR
float3 throughOffice(float3 origin,float3 ray,inout uint seed){
    // Trace actual roller blinds, slab edges, desks, columns and opposite glazing.
    float3 gain=float3(.91,.95,.98);
    [loop] for(int layer=0;layer<3;layer++){
        Hit h=trace(origin,ray,80,false);
        if(h.id<0) return gain*outside(origin,ray);
        Solid item=Shapes[h.id];
        float3 p=origin+ray*h.t;
        if(item.kind!=2){
            float3 light=surface(item,p,h,ray,seed);
            // Indoor bounce plus attenuated daylight entering through the facade.
            float sky=saturate(.5+.5*h.normal.y);
            float atten=lerp(.48,.13,smoothstep(.3,5,h.t));
            return gain*(light*atten+item.tint*(.022+.045*sky));
        }
        gain*=float3(.50,.62,.66);
        origin=p-h.normal*(2*item.h.z+.0008);
    }
    return 0;
}
#endif

float3 glassLight(Solid s,float3 p,Hit hit,float3 ray,inout uint seed){
    // Narrow cut edges are a gasket, not another view through the room.
    if(abs(dot(hit.normal,s.forward))<.9) return float3(.015,.021,.026);
    float2 q=hit.local.xy;
    float2 pos=q/s.h.xy;
    float variation=hash(float2(s.id,1.7));
    float phase=variation*6.2831853;
    // Gentle pane bow and roller wave in pane-local metres, stable between eyes.
    float2 slope=pos*(.00055+.0012*variation);
    slope+=float2(.00018*sin(q.x*11+phase),.00024*sin(q.y*18+phase));
    slope+=.000045*unitRandom(seed).xy;
    float3 n=normalize(hit.normal+slope.x*s.right+slope.y*s.up);
    float cosAir=max(.001,saturate(-dot(n,ray)));
    float3 inside=refract(ray,n,1/1.52);
    float cosGlass=max(.001,-dot(n,inside));
    float F=dielectric(cosAir,cosGlass);
    float3 dir=reflect(ray,n);
    float3 front=p+hit.normal*.0007;
    float3 exterior=reflectedWorld(front,dir,seed);

    // Offsets are tangential to the mesh. Ghost rays share the same world
    // projection as the main reflection, instead of a fixed screen-space blur.
    float3 inGlass=inside/max(.1,-dot(hit.normal,inside))+hit.normal;
    float3 inGap=ray/max(.025,-dot(hit.normal,ray))+hit.normal;
    float3 paneShift=inGlass*(2*s.h.z);
    float3 gapShift=inGap*.012;
    float3 offset=2*(paneShift+gapShift);
    float2 ghostQ=q+localVec(s,offset).xy;
    float3 inner=0;
    if(all(abs(ghostQ)<s.h.xy))
        inner=reflectedWorld(front+offset,dir,seed);
    // Incoherent slab reflectance, with a modest neutral solar-control coating.
    float slab=2*F/(1+F);
#ifdef OFFICE_INTERIOR
    float3 coat=float3(.105,.152,.177)*(.96+.08*variation);
#else
    float3 coat=float3(.032,.047,.054);
#endif
    float3 primary=slab+(1-slab)*coat;
    float3 secondary=(1-primary)*(1-primary)*slab/(1-primary*slab);
    float3 reflected=exterior*primary+inner*secondary;
    float3 transmitted=0;
    if(Climate.y>0){
#ifdef OFFICE_INTERIOR
        float3 back=p-hit.normal*(4*s.h.z+.012+.0008)+2*paneShift+gapShift;
        float3 room=throughOffice(back,ray,seed);
#else
        float3 room=residentialRoom(s,p,q+localVec(s,paneShift).xy,ray,variation);
#endif
        float3 absorption=exp(-float3(.19,.073,.052)/cosGlass);
        transmitted=room*Climate.y*absorption*(1-primary-secondary);
    }
    float2 edge=s.h.xy-abs(q);
    float dist=min(edge.x,edge.y);
    float dirt=.005*noise(q*5.8+s.id)+.047*pow(noise(q*165+s.id),9);
    dirt+=.028*(1-smoothstep(0,.022,dist))*noise(q*43+s.id);
    return lerp(reflected+transmitted,float3(.25,.24,.22),dirt)
           *(.75+.25*smoothstep(0,.009,dist));
}
