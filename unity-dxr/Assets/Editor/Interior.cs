using UnityEngine.Rendering.HighDefinition;
using UnityEngine;
using UnityEditor;
public partial class ResidenceDXR {
    void Interior(int j,float b){
        foreach(float x in new[]{-4.77f,1.34f,5.2f}){
            float z=x<0?.62f:x<3?.12f:-.59f;
            float w=x<0?3.33f:x<3?2.43f:3.36f;
            if(j%3==0||x>3&&j==1){
                int n=(int)F(11,46);
                for(int k=0;k<n;k++)
                    Add(V(x,b+2.6f-k*.036f,z),V(w,.005f,.046f),0xd2c8b0,8,0,Quaternion.Euler(32,0,0));
                B(x,b+2.6f-n*.036f,z,w,.03f,.04f,0x968974,8);
            }else{
                foreach(int sign in new[]{-1,1}){
                    int n=(int)F(3,15);
                    for(int k=0;k<n;k++)
                        Add(V(x+sign*(w*.5f-k*.057f),b+(x<0?1.47f:1.84f),z+.038f*Mathf.Sin(k*1.1f)),V(.091f,x<0?2.53f:1.79f,.014f),j%2==0?0xd1c7b3:0x95a2a0,8,0,Q(35*Mathf.Cos(k*1.1f)));
                }
            }
            B(x+.36f,b+.64f,1.31f,1.13f,1.28f,.45f,0x927960,8);
            B(x-.61f,b+.83f,1.1f,.86f,.033f,.41f,0xb29878,8);
        }
    }
    Material Botanical(string label){
        if(library.TryGetValue(label,out var mat))return mat;
        string key=label,alpha=null;
        if(label.Contains("leaves")){key=label+"_diff";alpha=label+"_alpha";}
        if(label=="tree_small_02_trunk")key="tree_small_02_Diffuse";
        if(label=="tree_small_02_branches")key="tree_small_02_branch_diff";
        if(label=="potted_plant_02_pot")key=label+"_diff";
        if(label=="shrub_02"){key="shrub_02_Diffuse";alpha="shrub_02_Alpha";}
        var tex=Load(key);
        mat=new Material(Shader.Find("HDRP/Lit")){name=label};
        if(alpha!=null){
            var mask=Load(alpha,true);
            var c=tex.GetPixels32();var a=mask.GetPixels32();
            for(int i=0;i<c.Length;i++)c[i].a=a[i].r;
            var rgba=new Texture2D(tex.width,tex.height,TextureFormat.RGBA32,true,false);
            rgba.SetPixels32(c);rgba.Apply(true,true);
            Object.DestroyImmediate(tex);Object.DestroyImmediate(mask);tex=rgba;
            HDMaterial.SetAlphaClipping(mat,true);HDMaterial.SetAlphaCutoff(mat,.46f);
            mat.SetFloat("_DoubleSidedEnable",1);mat.SetFloat("_DoubleSidedNormalMode",0);
            mat.SetColor("_BaseColor",new Color(.93f,1,.9f,1));
        }
        mat.SetFloat("_Smoothness",.26f);
        mat.SetTexture("_BaseColorMap",tex);HDMaterial.ValidateMaterial(mat);
        library[label]=mat;
        return mat;
    }
    void Model(string name,Vector3 pos,float height,float turn,int choice=-1){
        var orig=AssetDatabase.LoadAssetAtPath<GameObject>("Assets/Scans/"+name+"_fbx.fbx");
        var obj=Object.Instantiate(orig);
        var lod=obj.GetComponent<LODGroup>();if(lod)Object.DestroyImmediate(lod);
        obj.transform.rotation=Q(turn)*obj.transform.rotation;
        var all=obj.GetComponentsInChildren<MeshRenderer>();
        bool first=true;Bounds bb=new Bounds();
        for(int i=0;i<all.Length;i++){
            var r=all[i];
            if(choice>=0&&i!=choice){r.enabled=false;continue;}
            if(first)bb=r.bounds;else bb.Encapsulate(r.bounds);first=false;
            r.sharedMaterials=System.Array.ConvertAll(r.sharedMaterials,m=>Botanical(m.name));
        }
        float scale=height/bb.size.y;
        obj.transform.position=pos-(V(bb.center.x,bb.min.y,bb.center.z)-obj.transform.position)*scale;
        obj.transform.localScale*=scale;
    }
    void Planter(float x,float y,float z,float width){
        Model("potted_plant_02",V(x,y,z),width*.63f,x*40);
    }
    void Landscape(){
        Model("tree_small_02",V(-9.45f,0,-4.51f),11.6f,28);
        Model("tree_small_02",V(12.75f,0,-1.32f),9.3f,44);
        Model("tree_small_02",V(-2.68f,0,-13.2f),9.15f,138);
        Model("tree_small_02",V(12.59f,0,-15.3f),11.5f,167);
        for(int s=-1;s<=1;s+=2){
            for(int k=0;k<15;k++){
                Model("shrub_02",V(s*(8.96f+.29f*Mathf.Sin(k)),0,7-k*1.62f),F(1.1f,2.1f),k*57,k%4);
            }
        }
        for(int i=1;i<7;i++){
            Model("potted_plant_02",V(-3.65f,i*3.35f+.14f,-.81f),F(1.14f,2.17f),i*38);
            Model("potted_plant_02",V(3.92f,i*3.35f+.96f,-.63f),.77f,41*i);
        }
    }
}
