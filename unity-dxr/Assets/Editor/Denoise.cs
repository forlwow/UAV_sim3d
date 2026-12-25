using System;
using System.Runtime.InteropServices;
using UnityEngine;

// Unity 2022.3 for Windows ships OIDN 1.x in the Editor directory.
// This pass processes the final, tone-mapped camera readback only.
static class Denoise {
    const string Lib="OpenImageDenoise";
    [DllImport(Lib)] static extern IntPtr oidnNewDevice(int type);
    [DllImport(Lib)] static extern void oidnCommitDevice(IntPtr d);
    [DllImport(Lib)] static extern void oidnReleaseDevice(IntPtr d);
    [DllImport(Lib)] static extern int oidnGetDeviceError(IntPtr d,out IntPtr message);
    [DllImport(Lib)] static extern IntPtr oidnNewFilter(IntPtr d,string name);
    [DllImport(Lib)] static extern void oidnSetFilter1b(IntPtr f,string name,byte value);
    [DllImport(Lib)] static extern void oidnSetSharedFilterImage(IntPtr f,string name,IntPtr ptr,int format,
        ulong width,ulong height,ulong offset,ulong pixelStride,ulong rowStride);
    [DllImport(Lib)] static extern void oidnCommitFilter(IntPtr f);
    [DllImport(Lib)] static extern void oidnExecuteFilter(IntPtr f);
    [DllImport(Lib)] static extern void oidnReleaseFilter(IntPtr f);
    static void Check(IntPtr device){
        if(oidnGetDeviceError(device,out var message)!=0)
            throw new Exception("OIDN "+Marshal.PtrToStringAnsi(message));
    }
    public static void Apply(Texture2D frame){
        var px=frame.GetPixels32();
        var rgb=new float[3*px.Length];
        for(int i=0;i<px.Length;i++){
            rgb[3*i]=px[i].r/255f;rgb[3*i+1]=px[i].g/255f;rgb[3*i+2]=px[i].b/255f;
        }
        var pinned=GCHandle.Alloc(rgb,GCHandleType.Pinned);
        IntPtr d=IntPtr.Zero,f=IntPtr.Zero;
        try {
            d=oidnNewDevice(0);Check(d);
            oidnCommitDevice(d);Check(d);
            f=oidnNewFilter(d,"RT");Check(d);
            foreach(string channel in new[]{"color","output"})
                oidnSetSharedFilterImage(f,channel,pinned.AddrOfPinnedObject(),3,(ulong)frame.width,(ulong)frame.height,0,0,0);
            oidnSetFilter1b(f,"srgb",1);
            oidnCommitFilter(f);Check(d);
            oidnExecuteFilter(f);Check(d);
        } finally {
            if(f!=IntPtr.Zero)oidnReleaseFilter(f);
            if(d!=IntPtr.Zero)oidnReleaseDevice(d);
            pinned.Free();
        }
        byte Mix(byte source,float filtered)=>(byte)Mathf.Clamp(Mathf.RoundToInt(.11f*source+.89f*255f*filtered),0,255);
        for(int i=0;i<px.Length;i++)
            px[i]=new Color32(Mix(px[i].r,rgb[3*i]),Mix(px[i].g,rgb[3*i+1]),Mix(px[i].b,rgb[3*i+2]),255);
        frame.SetPixels32(px);frame.Apply();
        Debug.Log("STUDY OIDN RT sRGB mix 0.89");
    }
}
