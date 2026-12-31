using UnityEngine;
public partial class Courtyard {
    const int Wall=0xe4dfc9, Rim=0xc9c8bc, Metal=0x505961, Seal=0x1e252a, White=0xe8e7df;
    void Window(float x,float y,float z,float w,float h,int count,bool transom=false,float angle=0){
        Quaternion q=Q(angle);
        Vector3 c=V(x,y,z);
        float pitch=w/count;
        float finish=F(0,1);
        for(int j=0;j<(transom?2:1);j++){
            float height=transom?(j==0?h-.43f:.43f):h;
            float ay=transom?(j==0?-.215f:h/2-.215f):0;
            for(int i=0;i<count;i++){
                var origin=c+q*V((i+.5f)*pitch-w/2,ay,0);
                Add(origin,V(pitch-.062f,height-.062f,.008f),0xb4d0d5,2,finish,q);
                foreach(int s in new[]{-1,1}){
                    Add(origin+q*V(s*(pitch/2-.015f),0,-.01f),V(.03f,height,.085f),Metal,1,0,q);
                    Add(origin+q*V(0,s*(height/2-.015f),-.01f),V(pitch-.06f,.03f,.085f),Metal,1,0,q);
                    Add(origin+q*V(s*(pitch/2-.034f),0,-.007f),V(.009f,height-.06f,.029f),Seal,1,0,q);
                    Add(origin+q*V(0,s*(height/2-.034f),-.007f),V(pitch-.06f,.009f,.029f),Seal,1,0,q);
                }
                if(j==0&&i==1&&count>2)
                    Add(origin+q*V(.5f*pitch-.046f,-.13f,-.064f),V(.029f,.145f,.036f),0xb5b2a5,1,0,q);
            }
        }
    }
    void Planter(float x,float y,float z,float width){
        B(x,y+.14f,z,width,.28f,.27f,0x94563e,1);
        B(x,y+.265f,z,width+.06f,.06f,.31f,0xb96d49,1);
        for(int i=0;i<45;i++){
            var p=V(x+F(-.5f,.5f)*width,y+F(.30f,.52f),z+F(-.12f,.12f));
            Add(p,V(.053f,.179f,.012f),i%8==0?0x9e485a:0x435d2c,3,F(.65f,1.35f),UnityEngine.Random.rotationUniform,1);
        }
    }
    void AC(float x,float y){
        B(x,y,-.315f,.856f,.55f,.327f,0xdddcd0,1);
        B(x+.285f,y,-.481f,.014f,.522f,.009f,0xa6a69e,1);
        B(x+.343f,y+.193f,-.484f,.096f,.034f,.006f,0x677b92,1);
        B(x-.085f,y,-.483f,.497f,.497f,.01f,0x5a605f,4);
        for(int i=0;i<2;i++){
            float xx=x+(i-.5f)*.65f;
            B(xx,y-.31f,-.32f,.044f,.055f,.46f,0x666a67,1);
            B(xx,y-.16f,-.13f,.043f,.61f,.04f,0x666a67,1);
            Rod(V(xx,y-.32f,-.5f),V(xx,y-.58f,-.12f),.013f,0x75726b);
        }
        Rod(V(x-.45f,y-.09f,-.34f),V(x-.82f,y-.28f,-.20f),.031f,Rim);
    }
    void Crown(Vector3 start,Vector3 dir,int depth){
        var end=start+dir;
        Rod(start,end,.008f*Mathf.Pow(1.91f,depth),0x66523b);
        if(depth>0){
            for(int i=0;i<3;i++){
                Vector3 d=dir.normalized+UnityEngine.Random.onUnitSphere*1.21f+Vector3.up*.22f;
                Crown(end,d.normalized*dir.magnitude*F(.61f,.83f),depth-1);
            }
        } else {
            for(int twig=0;twig<5;twig++){
                var tip=end+Vector3.Scale(UnityEngine.Random.onUnitSphere,V(.49f,.40f,.51f));
                Rod(end,tip,.0036f,0x6f6540);
                for(int i=0;i<14;i++){
                    Vector3 p=Vector3.Lerp(end,tip,F(.16f,1.13f))+UnityEngine.Random.insideUnitSphere*.064f;
                    Add(p,V(F(.054f,.102f),.009f,F(.11f,.218f)),i%2==0?0x697e3d:0x425d30,3,F(.45f,1.6f),UnityEngine.Random.rotationUniform,1);
                }
            }
            // A second, perforated canopy inside the individual twig and leaf silhouettes.
            float phase=Vector3.Dot(end,V(138,733,231));
            float scale=1.23f+.31f*Mathf.Sin(phase);
            Add(end,V(1.07f,.88f,1.25f)*scale,0x485e2b,7,1,Q(phase),1);
            for(int j=0;j<4;j++){
                float a=phase+1.57f*j;
                Vector3 b=end+V(.43f*Mathf.Sin(a),.12f+.28f*Mathf.Sin(a*3.3f),.45f*Mathf.Cos(a));
                Add(b,V(.67f,.55f,.84f)*scale,0x657e3a,7,1,Q(phase+j*76),1);
            }
        }
    }
    void Garden(float x,float z,float w,float length){
        B(x,.062f,z,w,.124f,length,Rim);
        B(x,.116f,z,w-.23f,.061f,length-.23f,0x617043,6);
        for(int i=0;i<175;i++){
            float r=F(.19f,.52f);
            Add(V(x+F(-.4f,.4f)*w,.3f,z+F(-.43f,.43f)*length),V(r*1.45f,F(.56f,1.09f),r*1.96f),i%4==0?0x586f30:0x3c5729,7,F(.5f,1.14f),UnityEngine.Random.rotationUniform,1);
        }
    }
    void Build(){
        B(0,13.4f,4.41f,14,26.8f,7.15f,0xb8b4a7);
        B(0,13.5f,8,14.3f,27,.45f,Rim);
        B(0,27,3.35f,14.5f,.32f,9.98f,Wall);
        B(0,27.2f,3.35f,14.62f,.09f,10.08f,Metal,1);
        B(0,27.65f,4,10,1.15f,6,Rim);
        B(0,-.14f,0,84,.28f,40,0x969892,5);
        B(0,-.05f,23,84,.10f,7,0x5a623b,6);
        B(0,.56f,18,74,1.12f,.35f,0x998f7e);
        B(0,1.17f,18,74,.1f,.48f,0x766f63,1);
        for(int s=0;s<=4;s++)B(-6.72f+3.36f*s,1.675f,-.09f,.56f,3.35f,.89f,Rim);
        for(int s=0;s<4;s++){
            float x=-5.04f+s*3.36f;
            Window(x,1.62f,.31f,2.82f,3.24f,2,true);
            for(int i=-1;i<=1;i+=2)Rod(V(x+.104f*i,1.1f,.19f),V(x+.104f*i,1.69f,.19f),.019f,White);
        }
        B(0,3.3f,-.23f,14,.18f,1.95f,Metal,1);
        for(int j=1;j<8;j++){
            float b=j*3.35f,y=b+1.85f;
            // Recessed balcony, parapet, drip edge, potted plants and clothes rails.
            B(-4.77f,b+.03f,-.71f,4.46f,.21f,2.85f,Wall);
            B(-4.77f,b+.55f,-1.93f,4.46f,.91f,.19f,Wall);
            B(-4.77f,b+1.05f,-1.93f,4.51f,.095f,.25f,Rim);
            B(-4.77f,b+1.096f,-1.93f,4.55f,.025f,.29f,Metal,1);
            B(-6.91f,b+.56f,-.83f,.18f,1.01f,2.24f,Wall);
            B(-4.77f,b+3.04f,.47f,4.46f,.62f,.83f,Wall);
            B(-6.78f,y,.19f,.44f,3.02f,1.36f,Wall);
            B(-2.79f,b+1.675f,.39f,.58f,3.35f,1.13f,Wall);
            Window(-4.82f,b+1.44f,.32f,3.48f,2.67f,3,true);
            Rod(V(-6.56f,b+2.85f,-1.27f),V(-3.1f,b+2.85f,-1.27f),.021f,Metal);
            if(j%3!=1)Planter(-6.04f+.31f*(j%3),b+1.11f,-1.9f,.74f+.16f*(j%4));
            if(j%2==1)Planter(-3.42f-.21f*(j%3),b+1.11f,-1.92f,.69f);
            // Recessed casements, side hinged on alternate levels.
            B(-1.27f,b+.52f,.31f,2.54f,1.04f,.84f,Wall);
            B(-1.27f,b+3.01f,.31f,2.54f,.68f,.84f,Wall);
            B(-2.3f,y,.31f,.48f,1.68f,.84f,Wall);
            B(-.52f,y,.31f,1.04f,1.68f,.84f,Wall);
            B(-1.55f,y-.85f,-.119f,1.18f,.082f,.41f,Rim);
#if CLOSED_PANE_48
            if(j%3==2 && j!=2){
#else
            if(j%3==2){
#endif
                B(-1.55f,y,.47f,1.03f,1.64f,.08f,0x27282b);
                Window(-1.55f-.103f,y,-.381f,1.024f,1.63f,1,false,37);
            }else Window(-1.55f,y,0,1.024f,1.63f,1);
            if(j==1||j==3||j==6)AC(-1.31f,b+.56f);
            // Three-light bay with top lights.
            B(1.65f,b+.47f,.28f,3.3f,.94f,.78f,Wall);
            B(1.65f,b+3.055f,.28f,3.3f,.59f,.78f,Wall);
            B(1.35f,y-.962f,-.16f,2.97f,.173f,.88f,Rim);
            B(1.35f,y+.98f,-.16f,2.96f,.18f,.88f,Wall);
            B(1.35f,y-.895f,-.575f,2.99f,.045f,.121f,0x837f74,1);
            B(.039f,y,-.027f,.135f,1.82f,.95f,Wall);
            B(2.91f,y,.01f,.78f,1.82f,.236f,Wall);
            B(2.637f,y,-.24f,.116f,1.82f,.53f,Wall);
            Window(1.343f,y,-.465f,2.48f,1.82f,3,true);
            // Projecting corner with side return panes.
            B(5.15f,b+.472f,.063f,3.7f,.944f,2.39f,Wall);
            B(5.15f,b+2.98f,.063f,3.7f,.74f,2.39f,Wall);
            B(5.15f,y-.913f,-1.09f,3.76f,.083f,.198f,Metal,1);
            B(5.15f,y+.77f,-1.09f,3.76f,.071f,.194f,Rim);
            Window(5.15f,y-.07f,-1.08f,3.61f,1.66f,4);
            Window(6.96f,y-.07f,-.118f,1.94f,1.66f,2,false,-90);
            Window(3.34f,y-.07f,-.58f,1.03f,1.66f,1,false,90);
            B(4.98f,b,-1.135f,3.33f,.012f,.012f,0x88867a,1);
            for(int k=0;k<2;k++){
                float px=k==0?-2.331f:3.084f;
                Rod(V(px,b,-.198f),V(px,b+3.35f,-.198f),k==0?.048f:.032f,0xc0bba9);
                Rod(V(px,b+.37f,-.198f),V(px,b+.438f,-.198f),k==0?.058f:.041f,0x918c7c);
            }
            // Additional windows on the side elevation.
            for(int m=0;m<3;m++){
                float z=2.26f+2.24f*m;
                Window(7.041f,y,z,1.36f,1.54f,2,false,-90);
                B(7.088f,y-.82f,z,.25f,.12f,1.63f,Rim);
            }
        }
        B(-4.77f,26.81f,-.63f,4.46f,.21f,3.1f,Wall);
        Crown(V(-10.36f,0,-3.3f),V(.7f,4.82f,.03f),4);
        Crown(V(14.53f,0,-1.53f),V(.46f,3.12f,.075f),4);
        Crown(V(-9.31f,0,-12.52f),V(1,4.25f,.05f),4);
        Garden(-9,-4.5f,4.3f,14);
        Garden(12,-3.9f,6,21);
        Garden(-7.9f,-14,7,5);
        for(int side=-1;side<=1;side+=2){
            Garden(side*20,2,8,19);
            for(int k=0;k<3;k++){
               float x=side*17+F(-1,1),z=k*5.2f-4;
               Crown(V(x,0,z),V(F(-.36f,.36f),F(4f,6f),.21f),3);
            }
        }
        for(int k=0;k<4;k++){
            float x=3.6f*k-5.4f;
            B(x,.078f,-.96f,3.598f,.156f,2.86f,0x939088,5);
            B(x,.017f,-2.5f,3.598f,.084f,.47f,0x797974,5);
        }
    }
}
