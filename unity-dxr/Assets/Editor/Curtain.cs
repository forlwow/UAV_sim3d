using System.IO;
using UnityEngine;

public partial class ResidenceDXR {
    [System.Serializable] class Grid {
        public int columns,returns,floors;
        public float pitch,rise,joint;
    }

    // One continuous skin. Catalogue order is front, right, back, left.
    // Each face is numbered from the bottom, left to right as seen from outside.
    void Curtain(){
        var g=JsonUtility.FromJson<Grid>(File.ReadAllText("Maps/curtain.json"));
        float w=g.columns*g.pitch,d=g.returns*g.pitch,h=2*g.floors*g.rise;
        for(int face=0;face<4;face++){
            var q=Q(-90*face);
            int n=face%2==0?g.columns:g.returns;
            var basePoint=V(0,0,d/2)+q*V(0,0,-(face%2==0?d:w)/2);
            Vector3 At(float x,float y,float z)=>basePoint+q*V(x,y,z);
            void Bar(float x,float y,float z,float a,float b,float c,int colour)=>
                Add(At(x,y,z),V(a,b,c),colour,1,0,q);
            for(int j=0;j<2*g.floors;j++){
                float y=(j+.5f)*g.rise;
                for(int i=0;i<n;i++){
                    float x=(i+.5f-n*.5f)*g.pitch;
                    Add(At(x,y,0),V(g.pitch-g.joint,g.rise-g.joint,.008f),0x84b2bd,2,0,q);
                    // Recessed pressure plate and two narrow rubber gaskets.
                    foreach(int sign in new[]{-1,1}){
                        Bar(x+sign*(g.pitch/2-.027f),y,-.012f,.024f,g.rise,.041f,Seal);
                        Bar(x,y+sign*(g.rise/2-.027f),-.012f,g.pitch-g.joint,.024f,.041f,Seal);
                    }
                    if(j%2==1){
                        float top=(j+1)*g.rise;
                        // Uneven roller blinds behind identical modules.
                        float drop=F(0,1)<.44f?F(.31f,2.48f):.08f;
                        Bar(x,top-.3f-drop/2,.235f,g.pitch-.062f,drop,.015f,
                            (i+j)%5==0?0x949b9e:0xd6d6cf);
                        Bar(x,top-.30f-drop,.235f,g.pitch-.062f,.028f,.029f,Metal);
                    }
                }
            }
            for(int i=0;i<=n;i++){
                float x=(i-n*.5f)*g.pitch;
                Bar(x,h/2,.055f,.03f,h,.166f,Metal);
                Bar(x,h/2,-.029f,.018f,h,.004f,0x75848c);
            }
            for(int j=0;j<=g.floors*2;j++)
                Bar(0,j*g.rise,.039f,n*g.pitch,.03f,.134f,Metal);
            Bar(0,h+.065f,0,n*g.pitch+.16f,.13f,.23f,Metal);
        }
        // Recess the slab edge behind the glass. No opaque bands on the exterior.
        for(int f=0;f<=g.floors;f++){
            float y=f*2*g.rise;
            B(0,y,d/2,w-.36f,.31f,d-.36f,0x354355,8);
            if(f==g.floors)break;
            B(0,y+1.65f,d/2,4.6f,3.3f,3.6f,0xa4a099,8);
            B(0,y+2.99f,d/2,w-.76f,.12f,d-.76f,0xddddcf,8);
            for(int s=-1;s<=1;s+=2){
                float z=s<0?1.43f:d-1.43f;
                for(int i=-2;i<=2;i++){
                    float x=i*2.6f;
                    B(x,y+.91f,z,2.28f,.062f,.86f,0xbaa386,8);
                    B(x,y+.51f,z,.92f,.8f,.51f,0x727775,8);
                    B(x+.16f,y+1.24f,z,.08f,.62f,.095f,Seal,1);
                    B(x+.16f,y+1.37f,z,.73f,.44f,.062f,0x242b32,1);
                    B(x-.2f,y+2.91f,z,1.43f,.036f,.25f,White,1);
                }
                for(int i=-1;i<=1;i++){
                    B(s*6.7f,y+1.65f,d/2+i*3.9f,.46f,3.3f,.46f,0xb9bcbf,8);
                }
            }
        }
        B(0,h+.52f,d/2,w*.58f,1.04f,d*.62f,Metal,1);
        B(0,-.12f,0,90,.24f,76,0x9ea1a2,5);
        // Paver joints, curb, access lane and stainless bollards.
        B(0,.048f,3,46,.096f,24,0xcac8bc,5);
        B(0,.071f,-9.08f,46,.142f,.16f,0xcbc8bb,5);
        B(0,.015f,-14.1f,76,.03f,9.86f,0x545960,5);
        for(int i=-7;i<=7;i++)B(i*4.9f,.031f,-14.1f,2.41f,.003f,.125f,White,8);
        for(int i=-14;i<=14;i++)B(i*1.55f,.097f,-4.5f,.012f,.002f,9,Metal,8);
        for(int i=1;i<=6;i++)B(0,.097f,-i*1.45f,46,.002f,.012f,Metal,8);
        for(int i=-6;i<=6;i++){
            var foot=V(i*1.87f,.096f,-8.51f);
            Rod(foot,foot+Vector3.up*.82f,.077f,Metal);
            Rod(foot+Vector3.up*.684f,foot+Vector3.up*.738f,.079f,White);
        }
        // Entry canopy, pulls, planters and reflected street trees.
        B(0,3.32f,-1.16f,5.32f,.13f,2.55f,Metal,1);
        for(int s=-1;s<=1;s+=2){
            Rod(V(s*.48f,.85f,-.12f),V(s*.48f,1.53f,-.12f),.023f,White);
            Rod(V(s*2.28f,3.35f,-2.29f),V(s*1.95f,4.95f,0),.019f,Metal);
            B(s*5.2f,.33f,-1.43f,4.25f,.66f,1.11f,Rim);
            for(int i=0;i<6;i++)
                Model("shrub_02",V(s*(3.54f+i*.66f),.63f,-1.45f),F(.65f,1.25f),i*59,i%4);
            Model("tree_small_02",V(s*12.93f,0,-4.18f),8.3f,s*71);
            Model("tree_small_02",V(s*6.9f,0,-19.6f),10.8f,s*43);
        }
    }
}
