using UnityEngine;
using UnityEditor;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;
using System.Collections.Generic;
using System.IO;
using System;

public partial class ResidenceDXR {
    class Batch {
        public List<Vector3> verts=new List<Vector3>();
        public List<Vector2> tex=new List<Vector2>();
        public List<int> tris=new List<int>();
        public void Face(Vector3 a,Vector3 b,Vector3 c,Vector3 d,float scale=1.5f){
            int i=verts.Count;
            var right=(b-a).normalized;var up=(d-a).normalized;
            foreach(var p in new[]{a,b,c,d}){
                verts.Add(p);
                tex.Add(new Vector2(Vector3.Dot(p,right),Vector3.Dot(p,up))/scale);
            }
            tris.AddRange(new[]{i,i+1,i+2,i,i+2,i+3});
        }
        public void Finish(Material surface){
            var mesh=new Mesh{name=surface.name,indexFormat=IndexFormat.UInt32};
            mesh.SetVertices(verts);mesh.SetUVs(0,tex);mesh.SetTriangles(tris,0);mesh.RecalculateNormals();mesh.RecalculateTangents();
            var obj=new GameObject(surface.name);
            obj.AddComponent<MeshFilter>().sharedMesh=mesh;
            obj.AddComponent<MeshRenderer>().sharedMaterial=surface;
        }
    }
    Dictionary<Material,Batch> groups=new Dictionary<Material,Batch>();
    Dictionary<string,Material> library=new Dictionary<string,Material>();
    Texture2D Load(string key,bool linear=false){
        var t=new Texture2D(2,2,TextureFormat.RGBA32,true,linear);
        if(!t.LoadImage(File.ReadAllBytes("Maps/"+key+".jpg")))throw new Exception(key);
        t.name=key;t.anisoLevel=8;
        return t;
    }
    Texture2D Packed(string key,bool rough){
        Texture2D t=Load(key,true);
        var px=t.GetPixels32();
        for(int i=0;i<px.Length;i++){
            var c=px[i];
            px[i]=rough?new Color32(0,255,255,(byte)(255-c.r)):new Color32(255,c.g,255,c.r);
        }
        var map=new Texture2D(t.width,t.height,TextureFormat.RGBA32,true,true);
        map.SetPixels32(px);map.Apply(true,true);UnityEngine.Object.DestroyImmediate(t);
        return map;
    }
    Material Lit(int col,int type=0){
        string key=type+"-"+col.ToString("X6");
        if(library.TryGetValue(key,out var m))return m;
        m=new Material(Shader.Find("HDRP/Lit")){name=key};
        m.SetColor("_BaseColor",Shade(col));
        m.SetFloat("_Smoothness",type==1?.56f:.24f);
        if(type==1&&col==Metal)m.SetFloat("_Metallic",.67f);
        if(type==2){
            HDMaterial.SetSurfaceType(m,true);
            m.SetFloat("_RefractionModel",3);m.SetFloat("_Ior",1.78f);
            m.SetFloat("_Thickness",.009f);m.SetFloat("_ATDistance",.013f);
            m.SetColor("_BaseColor",Shade(0xb5cbd4,.055f));
            m.SetColor("_TransmittanceColor",Shade(0xc1d6dd));
            if(sequence!=null){
                // HDRP Lit thin transmission uses a 5 mm absorption path.
                float t=sequence.transmission;
                m.SetFloat("_ATDistance",.005f);
                m.SetColor("_BaseColor",Shade(0x162529,.002f));
                m.SetColor("_TransmittanceColor",new Color(t*.94f,t*.986f,t,1).gamma);
                m.SetFloat("_Ior",sequence.lighting=="glare"?2.28f:1.65f);
            }
            m.SetFloat("_Smoothness",1f);m.SetFloat("_DoubleSidedEnable",1f);
        }
        if(type==0||type==5){
            string which=type==5?"concrete_pavement_02":col==Wall?"concrete_wall_001":"grey_plaster_02";
            if(!library.TryGetValue(which,out var template)){
                m.SetTexture("_BaseColorMap",Load(which+"_Diffuse"));
                m.SetTexture("_NormalMap",Packed(which+"_nor_gl",false));
                m.SetFloat("_NormalScale",.64f);
                m.SetTexture("_MaskMap",Packed(which+"_Rough",true));
                m.SetFloat("_SmoothnessRemapMax",.59f);
                library[which]=m;
            }else{
                m.CopyPropertiesFromMaterial(template);
            }
            m.SetColor("_BaseColor",Shade(col)*1.18f);
        }
        HDMaterial.ValidateMaterial(m);
        library[key]=m;
        return m;
    }
    Batch Group(Material m){
        if(!groups.TryGetValue(m,out var batch)){batch=new Batch();groups[m]=batch;}
        return batch;
    }
    [Serializable] class Pane { public Vector3 center,normal; public Vector3[] corners; public int id; }
    [Serializable] class Catalogue { public string axes="metres, +X right +Y up +Z into building"; public List<Pane> panes=new List<Pane>(); }
    Catalogue catalogue=new Catalogue();
    void Add(Vector3 p,Vector3 dim,int color,int k=0,float finish=0,Quaternion rot=default(Quaternion),float shape=0){
        if(rot==default(Quaternion))rot=Quaternion.identity;
        var batch=Group(Lit(color,k));
        Vector3 x=rot*Vector3.right*dim.x*.5f,y=rot*Vector3.up*dim.y*.5f,z=rot*Vector3.forward*dim.z*.5f;
        if(k==2){
            batch.Face(p-x+y,p+x+y,p+x-y,p-x-y);
            catalogue.panes.Add(new Pane{id=catalogue.panes.Count,center=p,normal=-z.normalized,
                corners=new[]{p-x+y,p+x+y,p+x-y,p-x-y}});
            return;
        }
        for(int i=0;i<3;i++){
            batch.Face(p-z-x+y,p-z+x+y,p-z+x-y,p-z-x-y);
            batch.Face(p+z-x-y,p+z+x-y,p+z+x+y,p+z-x+y);
            var q=x;x=y;y=z;z=q;
        }
    }
    void B(float x,float y,float z,float w,float h,float d,int c,int k=0,float f=0)=>Add(V(x,y,z),V(w,h,d),c,k,f);
    void Rod(Vector3 a,Vector3 b,float rad,int col,int kind=1){
        var mesh=Group(Lit(col,kind));
        var q=Quaternion.FromToRotation(Vector3.up,b-a);
        Vector3 pt(float t)=>q*V(Mathf.Cos(t)*rad,0,Mathf.Sin(t)*rad);
        for(int i=0;i<12;i++){
            Vector3 r=pt(i*Mathf.PI/6),s=pt((i+1)*Mathf.PI/6);
            mesh.Face(a+r,b+r,b+s,a+s);
        }
    }
    void Finish(){
        foreach(var kv in groups)kv.Value.Finish(kv.Key);
        File.WriteAllText(Out+"geometry.json",JsonUtility.ToJson(catalogue,true));
    }
}
