// Minimal math surface for compiling the original procedural scenes without Unity.
using System;
using System.IO;
using N = System.Numerics;
using UnityEngine;

namespace UnityEngine {
    public struct Vector3 {
        public float x,y,z;
        public Vector3(float a,float b,float c){x=a;y=b;z=c;}
        public float this[int i] {get{return i==0?x:i==1?y:z;}}
        public static Vector3 right=new Vector3(1,0,0),up=new Vector3(0,1,0),forward=new Vector3(0,0,1),one=new Vector3(1,1,1);
        public static Vector3 operator +(Vector3 a,Vector3 b)=>new Vector3(a.x+b.x,a.y+b.y,a.z+b.z);
        public static Vector3 operator -(Vector3 a,Vector3 b)=>a+(-b);
        public static Vector3 operator -(Vector3 a)=>a*(-1);
        public static Vector3 operator *(Vector3 a,float k)=>new Vector3(a.x*k,a.y*k,a.z*k);
        public static Vector3 Scale(Vector3 a,Vector3 b)=>new Vector3(a.x*b.x,a.y*b.y,a.z*b.z);
        public static float Dot(Vector3 a,Vector3 b)=>a.x*b.x+a.y*b.y+a.z*b.z;
        public static Vector3 Lerp(Vector3 a,Vector3 b,float k)=>a+(b-a)*Math.Min(1,Math.Max(0,k));
        public float magnitude=> (float)Math.Sqrt(Dot(this,this));
        public Vector3 normalized=>this*(1/magnitude);
        public N.Vector3 vec=>new N.Vector3(x,y,z);
        public static Vector3 From(N.Vector3 v)=>new Vector3(v.X,v.Y,v.Z);
        public override string ToString()=>String.Format("{0:R} {1:R} {2:R}",x,y,z);
    }
    public struct Bounds {
        public Vector3 min,max;
        public Vector3 size=>max-min;
        public Bounds(Vector3 p, Vector3 s){ min=p-s*.5f; max=p+s*.5f; }
        public void Encapsulate(Bounds b){
            min=Vector3.From(N.Vector3.Min(min.vec,b.min.vec));
            max=Vector3.From(N.Vector3.Max(max.vec,b.max.vec));
        }
    }
    public struct Quaternion {
        public N.Quaternion q;
        public static Quaternion identity=>new Quaternion{q=N.Quaternion.Identity};
        public static Quaternion Euler(float x,float y,float z)=>new Quaternion{q=N.Quaternion.CreateFromYawPitchRoll(y*(float)Math.PI/180,0,0)};
        public static Quaternion FromToRotation(Vector3 a,Vector3 b){
            var d=b.normalized;
            var c=Vector3.Dot(a,d);
            return new Quaternion{q=c<-.999999f?new N.Quaternion(1,0,0,0):
                N.Quaternion.Normalize(new N.Quaternion(N.Vector3.Cross(a.vec,d.vec),1+c))};
        }
        public static Vector3 operator *(Quaternion a,Vector3 b)=>Vector3.From(N.Vector3.Transform(b.vec,a.q));
        public static bool operator ==(Quaternion a,Quaternion b)=>a.q==b.q;
        public static bool operator !=(Quaternion a,Quaternion b)=>a.q!=b.q;
        public override bool Equals(object o)=>o is Quaternion && this==(Quaternion)o;
        public override int GetHashCode()=>q.GetHashCode();
    }
    public static class Mathf {
        public static float Abs(float x)=>Math.Abs(x);
        public static float Pow(float x,float y)=>(float)Math.Pow(x,y);
        public static float Sin(float x)=>(float)Math.Sin(x);
        public static float Cos(float x)=>(float)Math.Cos(x);
    }
    public struct Color {
        public float r,g,b;
        public Color(float x,float y,float z){r=x;g=y;b=z;}
        static float Linear(float x)=>x<=.04045f?x/12.92f:Mathf.Pow((x+.055f)/1.055f,2.4f);
        public Color linear=>new Color(Linear(r),Linear(g),Linear(b));
    }
    public static class Random {
        static System.Random rng = new System.Random(6052);
        public static float Range(float a,float b)=>a+(b-a)*(float)rng.NextDouble();
        public static Vector3 insideUnitSphere {
            get {while(true){
                var p=new Vector3(Range(-1,1),Range(-1,1),Range(-1,1));
                if(p.magnitude>0 && p.magnitude<=1)return p;
            }}
        }
        public static Vector3 onUnitSphere=>insideUnitSphere.normalized;
        public static Quaternion rotationUniform {
            get {
                float t=Range(0,1), a=Range(0,6.2831853f), b=Range(0,6.2831853f);
                float u=(float)Math.Sqrt(1-t),v=(float)Math.Sqrt(t);
                return new Quaternion{q=new N.Quaternion(u*Mathf.Sin(a),u*Mathf.Cos(a),v*Mathf.Sin(b),v*Mathf.Cos(b))};
            }
        }
    }
}

public partial class Courtyard {
    // The compute renderer accepts analytic primitives, not the HDRP FBX trees.
    void Model(string model,Vector3 p,float height,float angle,int variant=0){
        if(model=="shrub_02")Add(p+Vector3.up*.35f,V(.74f,.72f,.78f)*height,0x53602b,7,.9f,Q(angle),1);
        else Crown(p,V(.11f,height*.36f,.12f),4);
    }
    static void Write(BinaryWriter b,Vector3 v){b.Write(v.x);b.Write(v.y);b.Write(v.z);}
    public static void Main(string[] args){
        System.Threading.Thread.CurrentThread.CurrentCulture=System.Globalization.CultureInfo.InvariantCulture;
        var scene=new Courtyard();
        if(args[0]=="curtain")scene.Curtain();else scene.Build();
        scene.Tree(System.Linq.Enumerable.ToList(System.Linq.Enumerable.Range(0,scene.shapes.Count)));
        using(var b=new BinaryWriter(File.Create("solids.bin")))foreach(var s in scene.shapes){
            Write(b,s.pos);b.Write(s.kind);Write(b,s.h);b.Write(s.finish);Write(b,s.right);b.Write(s.id);
            Write(b,s.up);b.Write(s.shape);Write(b,s.forward);b.Write(s.pad);Write(b,s.tint);b.Write(s.spare);
        }
        using(var b=new BinaryWriter(File.Create("nodes.bin")))foreach(var n in scene.nodes){
            Write(b,n.lo);b.Write(n.next);Write(b,n.hi);b.Write(n.leaf);
        }
        using(var w=new StreamWriter("shots.txt"))foreach(var s in Shots())
            w.WriteLine("{0} {1} {2} {3} {4:R} {5:R} {6:R} {7:R} {8:R} {9:R} {10}",s.name,s.eye,s.aim,s.sun.normalized,s.focal,s.spin,s.exposure,s.transmission,s.overcast,s.warm,s.calibrated?1:0);
        Console.WriteLine("{0} primitives, {1} panes",scene.shapes.Count,scene.catalogue.panes.Count);
    }
}
