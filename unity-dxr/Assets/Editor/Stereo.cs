using System;
using System.IO;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;

public partial class ResidenceDXR {
    [Serializable] class Sequence {
        public int target,frames,spp;
        public float distance_m,angle_deg,travel_m,transmission;
        public string lighting;
        public bool denoise;
        public float fx,fy,cx,cy,baseline_m;
    }
    [Serializable] class Capture {
        public Vector3 left,right,forward,up;
        public int index,samples,leftFree,rightFree;
    }
    Sequence sequence;
    void SetLight(Sequence s, HDRISky sky,Light sun,HDAdditionalLightData lamps,Exposure exposure){
        bool glare=s.lighting=="glare", inside=s.lighting=="interior";
        lamps.SetIntensity(inside?14000:47000,LightUnit.Lux);
        sky.exposure.Override(glare?16.4f:inside?13.9f:15.01f);
        exposure.fixedExposure.Override(inside?11.65f:12.24f);
        if(inside){
            var pane=catalogue.panes[s.target];
            var bulb=new GameObject("Interior bounce").AddComponent<Light>();
            bulb.type=LightType.Point;
            bulb.transform.position=V(pane.center.x,pane.center.y+.24f,1.03f);
            bulb.range=5;bulb.color=Shade(0xffedd6);
            var light=bulb.gameObject.AddComponent<HDAdditionalLightData>();
            light.SetIntensity(3600,LightUnit.Lumen);
        }
    }
    // Sample the pane interior against opaque building meshes. Leaves and
    // transparent panes are excluded. This is not a pixel segmentation mask.
    static int FreeRays(Pane p,Vector3 eye){
        int free=0;
        for(int i=0;i<5;i++)for(int j=0;j<5;j++){
            var target=p.corners[0]+(p.corners[1]-p.corners[0])*((i+.5f)/5)
                                   +(p.corners[3]-p.corners[0])*((j+.5f)/5);
            if(!Physics.Linecast(eye,target))free++;
        }
        return free;
    }
    // Let the editor advance its native frame and retire D3D12 descriptor heaps.
    // A single synchronous call for thousands of DXR dispatches exhausts them.
    void Record(Camera lens,RenderTexture rt){
        var steps=Pairs(lens,rt);
        void Tick(){
            int code=0;
            try {
                if(steps.MoveNext())return;
            } catch(Exception e){
                Debug.LogException(e);
                code=1;
            }
            EditorApplication.update-=Tick;
            lens.targetTexture=null;
            rt.Release();
            EditorApplication.Exit(code);
        }
        EditorApplication.update+=Tick;
    }
    System.Collections.IEnumerator Pairs(Camera lens,RenderTexture rt){
        foreach(var r in UnityEngine.Object.FindObjectsOfType<MeshRenderer>()){
            if(!groups.ContainsKey(r.sharedMaterial) || r.sharedMaterial.GetFloat("_SurfaceType")>0)continue;
            r.gameObject.AddComponent<MeshCollider>().sharedMesh=r.GetComponent<MeshFilter>().sharedMesh;
        }
        Physics.SyncTransforms();
        var s=sequence;
        var pane=catalogue.panes[s.target];
        var normal=pane.normal;
        var tangent=(pane.corners[1]-pane.corners[0]).normalized;
        var offset=s.distance_m*(normal+tangent*Mathf.Tan(Mathf.Deg2Rad*s.angle_deg));
        lens.transform.rotation=Quaternion.LookRotation(-offset,Vector3.up);
        var axis=lens.transform.right;
        // OpenCV pixel centres are integers. The frustum extends half a pixel beyond them.
        float w=rt.width,h=rt.height;
        lens.fieldOfView=2*Mathf.Atan(h/(2*s.fy))*Mathf.Rad2Deg;
        var projection=lens.projectionMatrix;
        projection.m00=2*s.fx/w;projection.m11=2*s.fy/h;
        projection.m02=1-2*(s.cx+.5f)/w;projection.m12=2*(s.cy+.5f)/h-1;
        lens.projectionMatrix=projection;
        var img=new Texture2D(rt.width,rt.height,TextureFormat.RGB24,false,true);
        Directory.CreateDirectory(Out+"left");
        Directory.CreateDirectory(Out+"right");
        using(var log=new StreamWriter(Out+"poses.jsonl")){
            for(int i=0;i<s.frames;i++){
                float progress=s.frames==1?0:i/(float)(s.frames-1)-.5f;
                var middle=pane.center+offset+tangent*(s.travel_m*progress);
                var pair=new Capture{index=i,forward=lens.transform.forward,up=lens.transform.up,samples=s.spp};
                for(int side=0;side<2;side++){
                    lens.transform.position=middle+axis*((side-.5f)*s.baseline_m);
                    if(side==0)pair.left=lens.transform.position;
                    else pair.right=lens.transform.position;
                    if(i==0 && side==0){
                        for(int k=0;k<3;k++)lens.Render();
                        Iteration(lens,out int instances);
                        if(instances<=0)throw new Exception("Empty DXR structure");
                        Debug.Log("STUDY stereo instances "+instances);
                    }
                    var pipe=(HDRenderPipeline)RenderPipelineManager.currentPipeline;
                    pipe.ResetPathTracing();
                    pipe.BeginRecording(s.spp,1f);
                    int iter=0;
                    try {
                        for(int j=0;j<s.spp+4 && iter<s.spp;j++){
                            pipe.PrepareNewSubFrame();lens.Render();
                            iter=Iteration(lens,out _);
                        }
                        if(iter!=s.spp)throw new Exception("Invalid sample count "+iter);
                        RenderTexture.active=rt;
                        img.ReadPixels(new Rect(0,0,w,h),0,0);img.Apply();
                        RenderTexture.active=null;
                        if(s.denoise)Denoise.Apply(img);
                        File.WriteAllBytes(Out+(side==0?"left/":"right/")+i.ToString("D6")+".png",img.EncodeToPNG());
                    } finally {pipe.EndRecording();}
                }
                pair.leftFree=FreeRays(pane,pair.left);pair.rightFree=FreeRays(pane,pair.right);
                log.WriteLine(JsonUtility.ToJson(pair));log.Flush();
                if(i%10==0)Debug.Log("STUDY pair "+i);
                yield return null;
            }
        }
        UnityEngine.Object.DestroyImmediate(img);
        Debug.Log($"STUDY stereo complete {s.frames} pairs {s.spp} spp");
    }
}
