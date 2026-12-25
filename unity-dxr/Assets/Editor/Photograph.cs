using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Collections.Generic;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;

public partial class ResidenceDXR {
    static string Out="Output/";
    static Vector3 V(float x,float y,float z)=>new Vector3(x,y,z);
    static Quaternion Q(float yaw)=>Quaternion.Euler(0,yaw,0);
    static float F(float a,float b)=>UnityEngine.Random.Range(a,b);
    static Color Shade(int c,float alpha=1)=>new Color(((c>>16)&255)/255f,((c>>8)&255)/255f,(c&255)/255f,alpha);
    static string Arg(string name,string fallback){
        var args=Environment.GetCommandLineArgs();int i=Array.IndexOf(args,"-"+name);
        return i<0?fallback:args[i+1];
    }
    static readonly BindingFlags flags=BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Instance;
    static int Iteration(Camera camera,out int count){
        var pipe=RenderPipelineManager.currentPipeline as HDRenderPipeline;
        if(pipe==null)throw new Exception("HDRP not running");
        var mgr=pipe.GetType().GetField("m_SubFrameManager",flags).GetValue(pipe);
        var data=mgr.GetType().GetMethod("GetCameraData",flags).Invoke(mgr,new object[]{camera.GetInstanceID()});
        object accel=data.GetType().GetField("accelSize",flags).GetValue(data);
        count=Convert.ToInt32(accel.GetType().GetField("instCount",flags).GetValue(accel));
        return Convert.ToInt32(data.GetType().GetField("currentIteration",flags).GetValue(data));
    }
    static Cubemap Sky(){
        var path="Assets/Scans/zawiszy_czarnego_hdri.hdr";
        var ti=(TextureImporter)AssetImporter.GetAtPath(path);
        if(ti.textureShape!=TextureImporterShape.TextureCube||ti.maxTextureSize!=2048){
            ti.textureShape=TextureImporterShape.TextureCube;
            ti.generateCubemap=TextureImporterGenerateCubemap.Cylindrical;
            ti.maxTextureSize=2048;
            ti.sRGBTexture=false;ti.textureCompression=TextureImporterCompression.Uncompressed;
            ti.SaveAndReimport();
        }
        var map=AssetDatabase.LoadAssetAtPath<Cubemap>(path);
        Debug.Log("STUDY HDR "+map.width);
        return map;
    }
    [Serializable] class Shot {
        public Vector3 eye,forward,right,up;
        public float fx,fy,cx,cy;
        public int width,height,spp;
        public string light;
        public string axes="Unity world metres. Pixel (0,0) is top left image boundary, +u right, +v down.";
    }
    static void Save(RenderTexture rt,string name){
        RenderTexture.active=rt;
        var img=new Texture2D(rt.width,rt.height,TextureFormat.RGB24,false,true);
        img.ReadPixels(new Rect(0,0,rt.width,rt.height),0,0);img.Apply();
        File.WriteAllBytes(Out+name+"-raw.png",img.EncodeToPNG());
        Denoise.Apply(img);
        File.WriteAllBytes(Out+name+".png",img.EncodeToPNG());
        UnityEngine.Object.DestroyImmediate(img);
        RenderTexture.active=null;
    }
    [MenuItem("Glass Lab/Render DXR study")]
    public static void Render(){
        var hd=GraphicsSettings.defaultRenderPipeline as HDRenderPipelineAsset;
        Debug.Log("STUDY GPU "+SystemInfo.graphicsDeviceName+" API "+SystemInfo.graphicsDeviceType+" DXR "+SystemInfo.supportsRayTracing+" HD "+hd);
        if(!hd||!hd.currentPlatformRenderPipelineSettings.supportRayTracing||!SystemInfo.supportsRayTracing)
            throw new Exception("DXR unavailable");
        Debug.Log("STUDY sky reflection face "+(int)hd.currentPlatformRenderPipelineSettings.lightLoopSettings.skyReflectionSize);
        ShaderUtil.allowAsyncCompilation=false;
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene,NewSceneMode.Single);
        UnityEngine.Random.InitState(6049);
        int width=int.Parse(Arg("width","960")),height=width*9/16;
        int spp=int.Parse(Arg("spp","12"));
        var env=new GameObject("Daylight").AddComponent<Volume>();
        env.isGlobal=true;env.priority=500;
        var profile=ScriptableObject.CreateInstance<VolumeProfile>();env.sharedProfile=profile;
        var visual=profile.Add<VisualEnvironment>(); visual.skyType.Override((int)SkyType.HDRI);
        var sky=profile.Add<HDRISky>();sky.hdriSky.Override(Sky());
        sky.exposure.Override(15.01f);sky.rotation.Override(230);
        var exposure=profile.Add<Exposure>();exposure.mode.Override(ExposureMode.Fixed);exposure.fixedExposure.Override(12.24f);
        var tone=profile.Add<Tonemapping>();tone.mode.Override(TonemappingMode.ACES);
        var fog=profile.Add<Fog>();fog.enabled.Override(false);
        var pt=profile.Add<PathTracing>();pt.enable.Override(true);pt.maximumSamples.Override(spp);
        pt.maximumDepth.Override(5);pt.minimumDepth.Override(1);pt.maximumIntensity.Override(7);
        var sun=new GameObject("Sun").AddComponent<Light>();sun.type=LightType.Directional;sun.shadows=LightShadows.Soft;RenderSettings.sun=sun;
        var lamps=sun.gameObject.AddComponent<HDAdditionalLightData>();lamps.type=HDLightType.Directional;lamps.angularDiameter=.68f;
        lamps.SetIntensity(47000,LightUnit.Lux);sun.color=Shade(0xfff9f2);
        sun.transform.rotation=Quaternion.LookRotation(V(.84f,-.91f,.72f));
        var lens=new GameObject("Camera").AddComponent<Camera>();lens.enabled=false;
        var data=lens.gameObject.AddComponent<HDAdditionalCameraData>();
        data.hasPersistentHistory=true;data.volumeLayerMask=~0;data.clearColorMode=HDAdditionalCameraData.ClearColorMode.Sky;
        data.antialiasing=HDAdditionalCameraData.AntialiasingMode.None;
        lens.nearClipPlane=.04f;lens.farClipPlane=185;
        var rt=new RenderTexture(width,height,24,RenderTextureFormat.ARGB32,RenderTextureReadWrite.sRGB);
        rt.Create();lens.targetTexture=rt;lens.aspect=(float)width/height;
        var world=new ResidenceDXR();
        string job=Arg("stereoJob","");
        Out="Output/";
        if(job!=""){
            if(!System.Text.RegularExpressions.Regex.IsMatch(job,"^[a-f0-9]{24}$"))throw new ArgumentException("job");
            Out+="Sequences/"+job+"/";
            world.sequence=JsonUtility.FromJson<Sequence>(File.ReadAllText(Out+"request.json"));
            if(world.sequence.spp!=spp || width!=960)throw new ArgumentException("Sequence settings");
        }
        world.Build();
        world.Finish();
        Debug.Log("STUDY built "+world.groups.Count+" groups");
        if(world.sequence!=null){
            world.SetLight(world.sequence,sky,sun,lamps,exposure);
            world.Record(lens,rt);
            return;
        }
        var names=Arg("views","facade,open,corner").Split(',');
        foreach(string shot in names){
            Vector3 aim;float fov;
            if(shot=="open"){lens.transform.position=V(1.83f,8.25f,-7.33f);aim=V(-.89f,8.48f,0);fov=30;}
            else if(shot=="corner"){lens.transform.position=V(9.25f,5.01f,-5.86f);aim=V(5.16f,5.22f,-.62f);fov=29;}
            else if(shot=="bay"){lens.transform.position=V(-1f,8.2f,-6.62f);aim=V(1.53f,8.42f,0);fov=27;}
            else if(shot=="balcony"){lens.transform.position=V(-2.53f,7.73f,-9.36f);aim=V(-3.81f,8.48f,0);fov=31;}
            else if(shot=="canopy"){lens.transform.position=V(-8.4f,5.96f,-11.83f);aim=V(-.26f,7.57f,0);fov=31;}
            else if(shot=="high"){lens.transform.position=V(10.61f,11.4f,-8.49f);aim=V(4.91f,8.53f,-.52f);fov=24;}
            else if(shot=="tower"){lens.transform.position=V(16.2f,5.1f,-36.44f);aim=V(0,13.04f,0);fov=45;}
            else if(shot=="facade"){lens.transform.position=V(6.34f,7.24f,-18.82f);aim=V(-.15f,8.52f,0);fov=28;}
            else throw new ArgumentException("Unknown view "+shot);
            bool soft=shot=="high",late=shot=="balcony";
            sky.rotation.Override(soft?211:late?223:230);
            lamps.SetIntensity(soft?1800:late?30500:47000,LightUnit.Lux);
            sun.color=Shade(late?0xffd6af:0xfff9f2);
            sun.transform.rotation=Quaternion.LookRotation(late?V(.88f,-.39f,.8f):V(.84f,-.91f,.72f));
            exposure.fixedExposure.Override(soft?11.61f:12.24f);
            lens.transform.LookAt(aim);lens.fieldOfView=fov;
            for(int k=0;k<3;k++)lens.Render();
            var pipeline=(HDRenderPipeline)RenderPipelineManager.currentPipeline;
            Debug.Log($"STUDY sun {sun.type} {sun.intensity} {lamps.intensity} sky {sky.exposure.value}");
            Iteration(lens,out int warmInstances);
            Debug.Log("STUDY DXR acceleration instances "+warmInstances);
            pipeline.ResetPathTracing();
            pipeline.BeginRecording(spp,1f);
            int instances=0,iter=0;
            var timer=System.Diagnostics.Stopwatch.StartNew();
            for(int j=0;j<spp+12&&iter<spp;j++){
                pipeline.PrepareNewSubFrame();
                lens.Render();
                iter=Iteration(lens,out instances);
                if(j<4||iter%16==0)Debug.Log($"STUDY {shot} frame {j} samples {iter}");
                if(iter==spp)Save(rt,shot);
            }
            pipeline.EndRecording();
            if(iter<spp || warmInstances<=0)throw new Exception("No confirmed path tracing accumulation");
            var t=lens.transform;
            float focal=.5f*height/Mathf.Tan(.5f*fov*Mathf.Deg2Rad);
            File.WriteAllText(Out+shot+".json",JsonUtility.ToJson(new Shot{
                light=soft?"diffuse":late?"late":"day",eye=t.position,forward=t.forward,right=t.right,up=t.up,
                fx=focal,fy=focal,cx=width*.5f,cy=height*.5f,width=width,height=height,spp=iter
            },true));
            Debug.Log($"STUDY SAVED {shot} {width}x{height} {iter} spp instances {warmInstances} time {timer.Elapsed.TotalSeconds:F2}s");
        }
        lens.targetTexture=null;rt.Release();
    }
}
