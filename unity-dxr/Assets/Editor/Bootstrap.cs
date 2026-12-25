using UnityEngine;
using UnityEditor;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;
public static class Bootstrap {
    public static void Check(){
        Debug.Log("DXR PROBE "+SystemInfo.graphicsDeviceName+" "+SystemInfo.graphicsDeviceType+" rayTracing "+SystemInfo.supportsRayTracing);
        PlayerSettings.colorSpace=ColorSpace.Linear;
        PlayerSettings.SetUseDefaultGraphicsAPIs(BuildTarget.StandaloneWindows64,false);
        PlayerSettings.SetGraphicsAPIs(BuildTarget.StandaloneWindows64,new[]{GraphicsDeviceType.Direct3D12});
        var hd=AssetDatabase.LoadAssetAtPath<HDRenderPipelineAsset>("Assets/Daylight.asset");
        bool create=!hd;
        if(create)hd=ScriptableObject.CreateInstance<HDRenderPipelineAsset>();
        var settings=hd.currentPlatformRenderPipelineSettings;
        settings.supportRayTracing=true;
        settings.lightLoopSettings.skyReflectionSize=SkyResolution.SkyResolution2048;
        hd.currentPlatformRenderPipelineSettings=settings;
        if(create)AssetDatabase.CreateAsset(hd,"Assets/Daylight.asset");
        GraphicsSettings.defaultRenderPipeline=hd;
        QualitySettings.renderPipeline=hd;
        EditorUtility.SetDirty(hd);
        AssetDatabase.SaveAssets();
        Debug.Log("DXR SETUP COMPLETE");
    }
}
