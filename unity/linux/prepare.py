"""Compile the repository's Unity scenes and HLSL compute shader for standalone Vulkan."""
import json
from pathlib import Path
import subprocess
import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ASSETS = ROOT / "unity/Assets"


def compile_shader(optical, scene, *, dynamic=False):
    src = (ASSETS / "Daylight.compute").read_text()
    src = src[src.index("struct Solid"):src.index("StructuredBuffer<Solid>")] + """
[[vk::binding(0,0)]] StructuredBuffer<Solid> Shapes;
[[vk::binding(1,0)]] StructuredBuffer<Branch> Nodes;
[[vk::binding(2,0)]] Texture2D<float4> Street;
[[vk::binding(3,0)]] Texture2D<float4> Inside;
[[vk::binding(4,0)]] SamplerState samplerStreet;
#define samplerInside samplerStreet
[[vk::binding(5,0)]] RWStructuredBuffer<float4> Result;
[[vk::push_constant]] cbuffer Params {
    float3 Eye; float e0; float3 Aim; float e1; float3 Sun; float e2;
    float4 Lens,Climate;
    int Count,SampleIndex,Samples,Calibrated;
};
""" + src[src.index("uint mixbits"):]
    Path("draw.hlsl").write_text(src.replace("Result[pixel.xy]", "Result[pixel.y*(uint)Lens.x+pixel.x]"))
    flags = ["-DOPTICAL_GLASS=1"] if optical else []
    if dynamic:
        flags.append("-DDYNAMIC_STEREO=1")
    if scene == "curtain":
        flags.append("-DOFFICE_INTERIOR=1")
    subprocess.run(["glslangValidator", "-D", *flags, "-I"+str(ASSETS), "-V", "--target-env", "vulkan1.1", "-S", "comp",
                    "-e", "Draw", "draw.hlsl", "-o", "draw.spv"], check=True)
    subprocess.run(["spirv-val", "--target-env", "vulkan1.1", "draw.spv"], check=True)


def xyz(a):
    return dict(zip("xyz", a.tolist()))


def compile_scene(scene, *, closed_48=False):
    src = (ASSETS / "Editor/Courtyard.cs").read_text().replace("using UnityEditor;", "")
    Path("Scene.cs").write_text(src[:src.index("    static Texture2D HDR")] +
                                src[src.index("    [Serializable] class Shot"):])
    # Mono's mcs lacks local functions. Lower the two local helpers to delegates.
    src = (ROOT / "unity-dxr/Assets/Editor/Curtain.cs").read_text()
    grid = json.loads((ROOT / "sim3d/curtain.json").read_text())
    values = ",".join(f"{k}={grid[k]}" + ("f" if isinstance(grid[k], float) else "")
                      for k in ("columns", "returns", "floors", "pitch", "rise", "joint"))
    src = src.replace("class ResidenceDXR", "class Courtyard").replace(
        'JsonUtility.FromJson<Grid>(File.ReadAllText("Maps/curtain.json"))', 'new Grid{' + values + '}')
    src = src.replace("Vector3 At(float x,float y,float z)=>",
                      "System.Func<float,float,float,Vector3> At=(x,y,z)=>").replace(
        "void Bar(float x,float y,float z,float a,float b,float c,int colour)=>",
        "System.Action<float,float,float,float,float,float,int> Bar=(x,y,z,a,b,c,colour)=>")
    Path("Curtain.cs").write_text(src)
    defines = ["-define:CLOSED_PANE_48"] if closed_48 else []
    subprocess.run(["mcs", *defines, "-optimize+", "-r:System.Numerics.dll", "-out:scene.exe", HERE / "Compat.cs",
                    ASSETS / "Editor/Building.cs", "Scene.cs", "Curtain.cs"], check=True)
    subprocess.run(["mono", "scene.exe", scene], check=True)
    solids = np.fromfile("solids.bin", dtype="<f4").reshape(-1, 24)
    glass = solids[solids[:, 3] == 2]
    if not np.isfinite(solids).all() or not len(glass):
        raise RuntimeError("Invalid geometry")
    panels = []
    for s in glass:
        p, x, y = s[:3], s[8:11]*s[4], s[12:15]*s[5]
        panels.append(dict(id=int(s[11]), center=xyz(p), normal=xyz(-s[16:19]),
                           corners=[xyz(a) for a in (p-x+y, p+x+y, p+x-y, p-x-y)]))
    Path("geometry.json").write_text(json.dumps(dict(axes="metres, +X right +Y up +Z into building",
                                                     panes=panels)))


def textures(optical):
    width = 16384 if optical else 4096
    for name, source, w in (("street", f"unity/zawiszy_czarnego_{width//1024}k", width),
                            ("inside", "empty_warehouse_01_2k", 2048)):
        path = ROOT / "assets" / (source + ".hdr")
        hdr = cv2.imread(str(path), -1)
        if hdr is None or hdr.shape != (w//2, w, 3):
            raise ValueError(f"Missing or invalid HDR {path}")
        # Stream the two mip levels in strips to bound peak RAM for the 16K HDRI.
        with open(name + ".bin", "wb") as output:
            for level in (0, 1):
                for row in range(0, w//2, 128):
                    rgb = hdr[row:row+128]
                    if level:
                        rgb = cv2.resize(rgb, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
                    rgba = cv2.cvtColor(rgb, cv2.COLOR_BGR2RGBA)
                    np.clip(rgba, 0, 65000, out=rgba)
                    rgba.astype("<f2").tofile(output)
        del hdr
    return width

