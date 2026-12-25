// Windows Unity Editor. Space in metres, +X right, +Y up, +Z into the facade.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEditor;
using Random = UnityEngine.Random;

public partial class Courtyard {
    const string dir="Output/";
    const int RenderWidth=960;
    struct Solid {
        public Vector3 pos; public float kind;
        public Vector3 h; public float finish;
        public Vector3 right; public float id;
        public Vector3 up; public float shape;
        public Vector3 forward; public float pad;
        public Vector3 tint; public float spare;
    }
    struct Branch { public Vector3 lo; public int next; public Vector3 hi; public int leaf; }
    [Serializable] class Panel { public int id; public Vector3 normal,center; public Vector3[] corners; }
    [Serializable] class Catalogue { public string axes="metres, +X right +Y up +Z into building, glass edge"; public List<Panel> panes=new List<Panel>(); }
    Catalogue catalogue=new Catalogue();
    List<Solid> shapes=new List<Solid>();
    List<Bounds> bounds=new List<Bounds>();
    List<Branch> nodes=new List<Branch>();
    static Vector3 V(float x,float y,float z)=>new Vector3(x,y,z);
    static Vector3 Abs(Vector3 v)=>V(Mathf.Abs(v.x),Mathf.Abs(v.y),Mathf.Abs(v.z));
    static Vector3 C(int rgb) {
        Color a=new Color(((rgb>>16)&255)/255f,((rgb>>8)&255)/255f,(rgb&255)/255f).linear;
        return V(a.r,a.g,a.b);
    }
    static float F(float a,float b)=>Random.Range(a,b);
    static Quaternion Q(float angle)=>Quaternion.Euler(0,angle,0);
    void Add(Vector3 p, Vector3 dim, int color, int type=0, float finish=0, Quaternion rot=default(Quaternion),float shape=0) {
        if(rot==default(Quaternion)) rot=Quaternion.identity;
        Vector3 x=rot*Vector3.right,y=rot*Vector3.up,z=rot*Vector3.forward,h=dim*.5f;
        int id=shapes.Count;
        shapes.Add(new Solid{pos=p,h=h,kind=type,finish=finish,tint=C(color),right=x,up=y,forward=z,id=id,shape=shape});
        var radius=Abs(x)*h.x+Abs(y)*h.y+Abs(z)*h.z;
        bounds.Add(new Bounds(p,radius*2+Vector3.one*.0001f));
        if(type==2)catalogue.panes.Add(new Panel{id=id,center=p,normal=-z,corners=new[]{
            p-x*h.x+y*h.y,p+x*h.x+y*h.y,p+x*h.x-y*h.y,p-x*h.x-y*h.y}});
    }
    void B(float x,float y,float z,float w,float h,float d,int c,int k=0,float f=0)=>Add(V(x,y,z),V(w,h,d),c,k,f);
    void Rod(Vector3 a, Vector3 b,float rad,int color,int k=1){
        Add((a+b)*.5f,V(rad*2,(a-b).magnitude,rad*2),color,k,0,Quaternion.FromToRotation(Vector3.up,b-a),2);
    }
    int Tree(List<int> indices) {
        int slot=nodes.Count;
        nodes.Add(default(Branch));
        var box=bounds[indices[0]];
        foreach(int i in indices) box.Encapsulate(bounds[i]);
        if(indices.Count>1){
            var v=box.size;
            int axis=v.x>v.y?(v.x>v.z?0:2):(v.y>v.z?1:2);
            indices.Sort((a,b)=>shapes[a].pos[axis].CompareTo(shapes[b].pos[axis]));
            int n=indices.Count/2;
            Tree(indices.GetRange(0,n));Tree(indices.GetRange(n,indices.Count-n));
        }
        nodes[slot]=new Branch{lo=box.min,hi=box.max,next=nodes.Count,leaf=indices.Count==1?indices[0]:-1};
        return slot;
    }
    static Texture2D HDR(string name,int w){
        Texture2D t=new Texture2D(w,w/2,TextureFormat.RGBAHalf,true,true);
        t.SetPixelData(File.ReadAllBytes(dir+name+".rgba16"),0);t.Apply(true,true);
        t.wrapModeV=TextureWrapMode.Clamp;t.filterMode=FilterMode.Trilinear;
        return t;
    }
    [MenuItem("Glass Lab/Render daylight study")]
    public static void Render(){
        Debug.Log("GLASS GPU "+SystemInfo.graphicsDeviceName+" "+SystemInfo.graphicsDeviceType);
        Random.InitState(6052);
        var scene=new Courtyard();
        scene.Build();
        scene.Tree(Enumerable.Range(0,scene.shapes.Count).ToList());
        File.WriteAllText(dir+"geometry.json",JsonUtility.ToJson(scene.catalogue,true));
        Debug.Log("GLASS elements "+scene.shapes.Count);
        var street=HDR("street",4096);var inside=HDR("inside",2048);
        using(var objects=new ComputeBuffer(scene.shapes.Count,96))
        using(var bvh=new ComputeBuffer(scene.nodes.Count,32)){
            objects.SetData(scene.shapes);bvh.SetData(scene.nodes);
            var cs=AssetDatabase.LoadAssetAtPath<ComputeShader>("Assets/Daylight.compute");
            if(!cs || !cs.HasKernel("Draw"))throw new Exception("Daylight compute shader did not compile");
            int kernel=cs.FindKernel("Draw");
            cs.SetBuffer(kernel,"Shapes",objects);cs.SetBuffer(kernel,"Nodes",bvh);cs.SetInt("Count",bvh.count);
            cs.SetTexture(kernel,"Street",street);cs.SetTexture(kernel,"Inside",inside);
            foreach(Shot shot in Shots()){
                int w=shot.width,h=shot.height;
                var rt=new RenderTexture(w,h,0,RenderTextureFormat.ARGBFloat,RenderTextureReadWrite.Linear){enableRandomWrite=true};
                rt.Create();cs.SetTexture(kernel,"Result",rt);
                cs.SetVector("Eye",shot.eye);cs.SetVector("Aim",shot.aim);cs.SetVector("Sun",shot.sun.normalized);
                cs.SetVector("Lens",new Vector4(w,h,shot.focal,shot.spin));
                cs.SetVector("Climate",new Vector4(shot.exposure,shot.transmission,shot.overcast,shot.warm));
                cs.SetInt("Samples",shot.samples);cs.SetInt("Calibrated",shot.calibrated?1:0);
                for(int i=0;i<shot.samples;i++){
                    cs.SetInt("SampleIndex",i);cs.Dispatch(kernel,(w+7)/8,(h+7)/8,1);
                    if(i%8==7) { // bound outstanding GPU work on desktop
                        RenderTexture.active=rt;
                        var barrier=new Texture2D(1,1,TextureFormat.RGBA32,false,true);
                        barrier.ReadPixels(new Rect(0,0,1,1),0,0);UnityEngine.Object.DestroyImmediate(barrier);
                        RenderTexture.active=null;
                    }
                }
                RenderTexture.active=rt;
                var frame=new Texture2D(w,h,TextureFormat.RGB24,false,true);
                frame.ReadPixels(new Rect(0,0,w,h),0,0);frame.Apply();
                File.WriteAllBytes(dir+shot.name+".png",frame.EncodeToPNG());
                File.WriteAllText(dir+shot.name+".json",JsonUtility.ToJson(shot,true));
                Debug.Log("GLASS done "+shot.name);
                RenderTexture.active=null;rt.Release();UnityEngine.Object.DestroyImmediate(rt);UnityEngine.Object.DestroyImmediate(frame);
            }
        }
        foreach(var tex in new[]{street,inside}) UnityEngine.Object.DestroyImmediate(tex);
    }
    [Serializable] class Shot {
        public string name; public Vector3 eye,aim,sun;
        public int width,height,samples; public bool calibrated;
        public float focal,spin,exposure,transmission,overcast,warm;
        public Shot(string label,Vector3 from, Vector3 look,float lens,Vector3 source,float env=.66f,float light=1,float trans=.68f,float clouds=0,float warmLight=.3f){
            name=label;eye=from;aim=look;focal=lens;sun=source;spin=env;exposure=light;transmission=trans;overcast=clouds;warm=warmLight;
            width=1600;height=900;samples=128;
        }
    }
    static IEnumerable<Shot> Shots(){
        var east=V(-.83f,.94f,-.75f);
        for(int i=0;i<2;i++){
            Vector3 eye=V(-.42f+.0608450062f*i,8.38f,-6.65f);
            yield return new Shot(i==0?"left":"right",eye,eye+Vector3.forward,838.91728f/960,east,.695f,1,.62f,.15f){calibrated=true,width=RenderWidth,height=540};
        }
        yield return new Shot("facade",V(7.5f,6.45f,-18),V(-.33f,8.42f,0),1.01f,east);
        yield return new Shot("balcony",V(-4.39f,7.72f,-9.2f),V(-2.4f,8.48f,0),.98f,east);
        yield return new Shot("open",V(2.56f,8.22f,-6.86f),V(-.65f,8.56f,0),1.09f,V(.62f,1.4f,-.8f),.69f,1,.7f,.10f);
        yield return new Shot("tower",V(15.3f,4.2f,-36.44f),V(0,13.34f,0),.686f,east);
        yield return new Shot("soft",V(5.91f,7.49f,-11.7f),V(1.86f,8.39f,-.11f),1.1f,east,.69f,.86f,.62f,.95f);
        yield return new Shot("oblique",V(8.54f,11.75f,-7.54f),V(4.95f,11.44f,-.89f),1.14f,V(.97f,.5f,-.79f),.72f,1.04f,.37f,.03f,.85f);
        foreach(float t in new[]{.1f,.9f})
            yield return new Shot(t<.5f?"dark":"clear",V(1.77f,5.24f,-5.39f),V(1.38f,5.22f,-.45f),1.06f,east,.692f,1,t,.17f);
        yield return new Shot("corner",V(8.51f,5.18f,-5.24f),V(4.91f,5.2f,-.8f),.93f,V(.8f,.54f,-.96f),.09f,1,.55f,0,.8f);
    }
}
